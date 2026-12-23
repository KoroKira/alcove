"""Invite-only onboarding: public requests, admin invitations, acceptance.

Free registration stays disabled in Keycloak. A public request never creates
an account; only an admin-issued, single-use, expiring token can.
"""
import hashlib
import json
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import FRONTEND_URL
from database.database import get_session
from database.models.invitation_model import InvitationRequestStore, InvitationStore
from application.notifications import notify, publish_many
from database.models.user_model import UserStore
from dependencies import UserSession, require_admin
from services.keycloak_admin import KeycloakAdminError, KeycloakAdminNotConfigured, create_user

logger = logging.getLogger(__name__)
invitations_router = APIRouter()
invite_page_router = APIRouter()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
NEUTRAL = {"status": "received", "message": "If this request is accepted, an invitation will be sent."}

class RequestIn(BaseModel):
    email: str = Field(max_length=320)
    message: str = Field(default="", max_length=1000)
    website: str = Field(default="", max_length=200)  # honeypot

class InviteIn(BaseModel):
    email: str = Field(max_length=320)
    expires_days: int = Field(default=7, ge=1, le=30)

class AcceptIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=12, max_length=200)
    name: str = Field(default="", max_length=120)
    lang: str = Field(default="", max_length=12)


# Invite acceptance page locales: the three realm locales. Anything else
# (de, zh-CN, unknown) falls back to French, the realm/app default.
INVITE_LOCALES = ("fr", "en", "es")

INVITE_STRINGS = {
    "fr": {
        "title": "Invitation Alcove",
        "heading": "Rejoindre",
        "intro": "Cette invitation crée ton compte. Alcove est sur invitation uniquement.",
        "name": "Ton nom",
        "password": "Mot de passe (12 caractères minimum)",
        "button": "Créer mon compte",
        "creating": "Création du compte…",
        "created": "Compte créé.",
        "sign_in": "Se connecter",
        "invalid": "Invitation invalide ou expirée.",
        "not_configured": "Le service d'invitation n'est pas configuré.",
        "already_exists": "Un compte existe déjà avec cet e-mail.",
        "failed": "La création du compte a échoué.",
    },
    "en": {
        "title": "Alcove invitation",
        "heading": "Join",
        "intro": "This invitation creates your account. Alcove is invite-only.",
        "name": "Your name",
        "password": "Password (12+ characters)",
        "button": "Create my account",
        "creating": "Creating account…",
        "created": "Account created.",
        "sign_in": "Sign in",
        "invalid": "Invitation invalid or expired.",
        "not_configured": "Invitation service not configured.",
        "already_exists": "An account already exists with this email.",
        "failed": "Account creation failed.",
    },
    "es": {
        "title": "Invitación a Alcove",
        "heading": "Únete a",
        "intro": "Esta invitación crea tu cuenta. Alcove es solo por invitación.",
        "name": "Tu nombre",
        "password": "Contraseña (12 caracteres como mínimo)",
        "button": "Crear mi cuenta",
        "creating": "Creando la cuenta…",
        "created": "Cuenta creada.",
        "sign_in": "Iniciar sesión",
        "invalid": "Invitación no válida o caducada.",
        "not_configured": "El servicio de invitación no está configurado.",
        "already_exists": "Ya existe una cuenta con este correo electrónico.",
        "failed": "No se pudo crear la cuenta.",
    },
}


def _locale_from_accept_language(header):
    """First fr/en/es language in an Accept-Language header, by q-value.

    Regional variants map to their primary language (fr-CA -> fr,
    es-419 -> es); q=0 entries are refused languages and never win.
    Returns None when nothing supported is offered.
    """
    if not header:
        return None
    candidates = []
    for index, part in enumerate(header.split(",")):
        bits = [b.strip() for b in part.split(";")]
        if not bits or not bits[0]:
            continue
        primary = bits[0].lower().replace("_", "-").split("-")[0]
        quality = 1.0
        for bit in bits[1:]:
            if bit.startswith("q="):
                try:
                    quality = float(bit[2:])
                except ValueError:
                    quality = 0.0
        if quality > 0 and primary in INVITE_LOCALES:
            candidates.append((-quality, index, primary))
    return min(candidates)[2] if candidates else None


def _invite_locale(lang="", accept_language=None):
    """Page/acceptance language: explicit valid lang, else Accept-Language,
    else French (realm and app default)."""
    if lang in INVITE_LOCALES:
        return lang
    return _locale_from_accept_language(accept_language) or "fr"

def normalize_email(email: str) -> str:
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(422, "Invalid email")
    return email

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def _now():
    return datetime.now(timezone.utc)

async def _make_invitation(db: AsyncSession, email: str, created_by, days: int = 7):
    token = secrets.token_urlsafe(32)
    inv = InvitationStore(email=email, token_hash=hash_token(token), created_by=created_by,
                          expires_at=_now() + timedelta(days=days))
    db.add(inv)
    await db.commit()
    await db.refresh(inv)
    base = (FRONTEND_URL or "").rstrip("/")
    return inv, f"{base}/invite?token={token}"

def _inv_view(inv: InvitationStore):
    status = "accepted" if inv.accepted_at else "revoked" if inv.revoked_at else "expired" if inv.expires_at < _now() else "pending"
    return {"id": str(inv.id), "email": inv.email, "status": status,
            "expires_at": inv.expires_at.isoformat(), "created_at": inv.created_at.isoformat() if inv.created_at else None}

@invitations_router.post("/request", status_code=202)
async def request_invitation(payload: RequestIn, request: Request, db: AsyncSession = Depends(get_session)):
    email = normalize_email(payload.email)
    if payload.website:  # bot honeypot: neutral success, store nothing
        return NEUTRAL
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")
    ip_hash = hashlib.sha256(ip.encode()).hexdigest() if ip else None
    since = _now() - timedelta(hours=1)
    count = await db.scalar(select(func.count()).select_from(InvitationRequestStore).where(
        InvitationRequestStore.created_at >= since,
        (InvitationRequestStore.email == email) | (InvitationRequestStore.ip_hash == ip_hash)))
    if count and count >= 5:
        return NEUTRAL  # rate limited, indistinguishable response
    existing = await db.scalar(select(InvitationRequestStore).where(
        InvitationRequestStore.email == email, InvitationRequestStore.status == "pending"))
    if not existing:
        db.add(InvitationRequestStore(email=email, message=payload.message.strip(), ip_hash=ip_hash))
        # Notify admins in-app (issue #74); the webhook below stays as the
        # out-of-band channel. Roles are a JSONB list, filtered in Python.
        admins = (await db.execute(select(UserStore))).scalars().all()
        notifications = [
            await notify(db, user_id=a.id, type_="invitation_request",
                         actor_type="system", payload={"email": email})
            for a in admins if "admin" in (a.roles or [])
        ]
        await db.commit()
        await publish_many(notifications)
        logger.warning("Invitation request received for %s", email)
        webhook = os.getenv("INVITATION_NOTIFY_WEBHOOK_URL", "")
        if webhook:
            try:
                async with httpx.AsyncClient(timeout=5) as client:
                    await client.post(webhook, json={"event": "alcove_invitation_request", "email": email, "message": payload.message.strip()[:1000]})
            except Exception:
                logger.warning("Invitation notification webhook failed")
    return NEUTRAL

@invitations_router.get("/admin")
async def list_invitations(_: UserSession = Depends(require_admin), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(InvitationStore).order_by(InvitationStore.created_at.desc()).limit(100))).scalars().all()
    return [_inv_view(r) for r in rows]

@invitations_router.post("/admin", status_code=201)
async def create_invitation(payload: InviteIn, admin: UserSession = Depends(require_admin), db: AsyncSession = Depends(get_session)):
    inv, link = await _make_invitation(db, normalize_email(payload.email), admin.id, payload.expires_days)
    return {**_inv_view(inv), "invite_url": link}

@invitations_router.delete("/admin/{invitation_id}")
async def revoke_invitation(invitation_id: UUID, _: UserSession = Depends(require_admin), db: AsyncSession = Depends(get_session)):
    inv = await db.get(InvitationStore, invitation_id)
    if not inv:
        raise HTTPException(404, "Invitation not found")
    if not inv.accepted_at and not inv.revoked_at:
        inv.revoked_at = _now()
        await db.commit()
    return _inv_view(inv)

@invitations_router.get("/admin/requests")
async def list_requests(_: UserSession = Depends(require_admin), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(InvitationRequestStore).order_by(InvitationRequestStore.created_at.desc()).limit(100))).scalars().all()
    return [{"id": str(r.id), "email": r.email, "message": r.message, "status": r.status,
             "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]

@invitations_router.post("/admin/requests/{request_id}/approve", status_code=201)
async def approve_request(request_id: UUID, admin: UserSession = Depends(require_admin), db: AsyncSession = Depends(get_session)):
    req = await db.get(InvitationRequestStore, request_id)
    if not req or req.status != "pending":
        raise HTTPException(404, "Pending request not found")
    req.status = "approved"
    inv, link = await _make_invitation(db, req.email, admin.id)
    return {**_inv_view(inv), "invite_url": link}

@invitations_router.post("/admin/requests/{request_id}/reject")
async def reject_request(request_id: UUID, _: UserSession = Depends(require_admin), db: AsyncSession = Depends(get_session)):
    req = await db.get(InvitationRequestStore, request_id)
    if not req:
        raise HTTPException(404, "Request not found")
    if req.status == "pending":
        req.status = "rejected"
        await db.commit()
    return {"id": str(req.id), "status": req.status}

@invitations_router.post("/accept", status_code=201)
async def accept_invitation(
    payload: AcceptIn,
    db: AsyncSession = Depends(get_session),
    request: Request = None,
):
    # Errors shown on the invite page are localized like the page itself:
    # the language the page was rendered in (payload.lang), else the
    # request Accept-Language, else French. The same locale is stored on
    # the Keycloak user so password-reset e-mails follow it.
    locale = _invite_locale(
        payload.lang,
        request.headers.get("accept-language") if request is not None else None,
    )
    strings = INVITE_STRINGS[locale]
    inv = await db.scalar(select(InvitationStore).where(InvitationStore.token_hash == hash_token(payload.token)))
    if not inv or inv.accepted_at or inv.revoked_at or inv.expires_at < _now():
        raise HTTPException(400, strings["invalid"])
    try:
        user_id = await create_user(inv.email, payload.password, payload.name, locale=locale)
    except KeycloakAdminNotConfigured:
        raise HTTPException(503, strings["not_configured"])
    except KeycloakAdminError as exc:
        # Never surface the internal Keycloak error text to the invitee.
        logger.warning("Invitation acceptance failed: %s", exc)
        if "already exists" in str(exc):
            raise HTTPException(409, strings["already_exists"])
        raise HTTPException(502, strings["failed"])
    inv.accepted_at = _now()
    inv.keycloak_user_id = user_id or None
    notification = None
    if inv.created_by:
        notification = await notify(
            db, user_id=inv.created_by, type_="invitation_accepted",
            actor_type="system", payload={"email": inv.email},
        )
    await db.commit()
    await publish_many([notification])
    return {"status": "created", "email": inv.email}


def _invite_page_html(locale: str) -> str:
    s = INVITE_STRINGS[locale]
    js_strings = json.dumps(
        {key: s[key] for key in ("creating", "created", "sign_in", "invalid")},
        ensure_ascii=False,
    )
    return f"""<!doctype html><html lang="{locale}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{s["title"]}</title>
<style>body{{margin:0;font-family:system-ui,sans-serif;background:#17141f;color:#f4f1ff;display:grid;place-items:center;min-height:100vh}}
main{{width:min(420px,calc(100vw - 32px));background:#211c2e;border:1px solid #3a3152;border-radius:16px;padding:28px}}
h1{{font-size:24px;margin:0 0 8px}}.accent{{color:#afa9ec}}p{{color:#c9c2dd;line-height:1.5}}
label{{display:block;margin:16px 0 6px;font-size:14px}}input{{width:100%;box-sizing:border-box;padding:12px;border-radius:10px;border:1px solid #4a3f6b;background:#17141f;color:#fff}}
button{{width:100%;margin-top:20px;padding:13px;border:0;border-radius:10px;background:#534ab7;color:#fff;font-weight:600;cursor:pointer}}
#msg{{min-height:24px}}</style></head><body><main>
<h1>{s["heading"]} <span class="accent">Alcove</span></h1><p>{s["intro"]}</p>
<form id="f"><label>{s["name"]}<input name="name" autocomplete="name"></label>
<label>{s["password"]}<input name="password" type="password" required minlength="12" autocomplete="new-password"></label>
<button>{s["button"]}</button><p id="msg" role="status"></p></form></main>
<script>
const S={js_strings};
const token=new URLSearchParams(location.search).get('token')||'';
document.getElementById('f').addEventListener('submit',async e=>{{e.preventDefault();
const msg=document.getElementById('msg');msg.textContent=S.creating;
const r=await fetch('/api/invitations/accept',{{method:'POST',headers:{{'Content-Type':'application/json'}},
body:JSON.stringify({{token,name:e.target.name.value,password:e.target.password.value,lang:document.documentElement.lang}})}});
if(r.ok){{msg.innerHTML=S.created+' <a style="color:#afa9ec" href="/">'+S.sign_in+'</a>';e.target.querySelector('button').disabled=true;}}
else{{const d=await r.json().catch(()=>({{}}));msg.textContent=(typeof d.detail==='string'&&d.detail)||S.invalid;}}}});
</script></body></html>"""


@invite_page_router.get("/invite", response_class=HTMLResponse)
async def invite_page(request: Request):
    locale = _invite_locale(
        accept_language=request.headers.get("accept-language")
    )
    return HTMLResponse(
        _invite_page_html(locale),
        headers={"Content-Language": locale, "Vary": "Accept-Language"},
    )
