"""Backend internationalisation (lot A, 2026-12-23).

One small, dependency-free module for everything the backend itself
words in the user's language:

- locale normalisation (``fr`` / ``en`` / ``es`` / ``de`` / ``zh-CN``)
  from an explicit value or an ``Accept-Language`` header;
- localised creation defaults: pad display names, kanban column
  titles, database column names / status value. The French strings
  are the historical ones, byte for byte, so a caller that sends no
  locale sees exactly what it saw before;
- translation of user-visible error ``detail`` strings between
  French, English and Spanish. The codebase historically mixes
  French and English literals (routers + application layer); the
  catalogue below maps each known literal to the other two
  languages, and a short pattern list covers the frequent
  f-string shapes. Unknown messages pass through unchanged: this
  layer must never invent, drop or corrupt an error.

The ASGI middleware at the bottom applies the error translation to
JSON error responses only, and only when the request carries an
``Accept-Language`` header naming fr/en/es. Without the header the
response is byte-identical to before; success responses are never
touched; a non-string ``detail`` (the versioned API v1
``{"code", "message"}`` object, FastAPI validation lists) is never
touched either, so API v1 and MCP clients keep their contract.
"""

from __future__ import annotations

import json
import re
from typing import Optional

SUPPORTED_LOCALES = ("fr", "en", "es", "de", "zh-CN")
DEFAULT_LOCALE = "fr"
# Error details are translated between these three; de/zh-CN callers
# keep the original wording until the catalogue grows (honest limit,
# same policy as the starter-template content).
ERROR_LOCALES = ("fr", "en", "es")


def normalize_locale(value: object, default: str = DEFAULT_LOCALE) -> str:
    """Map any user-supplied locale-ish value to a supported locale.

    Accepts ``fr``, ``fr-FR``, ``EN_us``, ``zh``, ``zh-Hans-CN`` …
    Anything unrecognised (including ``None`` and empty strings)
    returns ``default``.
    """
    if not isinstance(value, str):
        return default
    tag = value.strip().lower().replace("_", "-")
    if not tag:
        return default
    if tag in ("zh", "zh-cn", "zh-hans", "zh-hans-cn"):
        return "zh-CN"
    primary = tag.split("-", 1)[0]
    if primary in ("fr", "en", "es", "de"):
        return primary
    if primary == "zh":
        return "zh-CN"
    return default


def locale_from_accept_language(header: Optional[str]) -> Optional[str]:
    """Best supported locale from an ``Accept-Language`` header.

    Honours q-values (stable for equal q, so header order wins ties)
    and skips ``*`` / unsupported tags. Returns ``None`` when the
    header is absent, empty or names no supported locale — callers
    use that to keep their historical behaviour untouched.
    """
    if not header or not isinstance(header, str):
        return None
    candidates: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        pieces = [piece.strip() for piece in part.split(";")]
        tag = pieces[0] if pieces else ""
        if not tag or tag == "*":
            continue
        quality = 1.0
        for param in pieces[1:]:
            if param.startswith("q="):
                try:
                    quality = float(param[2:])
                except ValueError:
                    quality = 0.0
        if quality <= 0:
            continue
        locale = normalize_locale(tag, default="")
        if locale:
            candidates.append((-quality, index, locale))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


def resolve_locale(
    explicit: object = None,
    accept_language: Optional[str] = None,
    default: str = DEFAULT_LOCALE,
) -> str:
    """Explicit locale first, then ``Accept-Language``, then default."""
    if isinstance(explicit, str) and explicit.strip():
        return normalize_locale(explicit, default=default)
    return locale_from_accept_language(accept_language) or default


# ── Creation defaults ────────────────────────────────────────────────
# Pad display names mirror the frontend's command.name* strings so a
# server-created pad is named exactly like a client-created one.

PAD_DEFAULT_NAMES: dict[str, dict[str, str]] = {
    "fr": {
        "canvas": "Page de dessin",
        "document": "Nouveau document",
        "kanban": "Nouveau kanban",
        "gantt": "Nouveau gantt",
        "latex": "Nouveau LaTeX",
        "database": "Nouvelle base de données",
    },
    "en": {
        "canvas": "Drawing page",
        "document": "New document",
        "kanban": "New kanban",
        "gantt": "New gantt",
        "latex": "New LaTeX",
        "database": "New database",
    },
    "es": {
        "canvas": "Página de dibujo",
        "document": "Nuevo documento",
        "kanban": "Nuevo kanban",
        "gantt": "Nuevo gantt",
        "latex": "Nuevo LaTeX",
        "database": "Nueva base de datos",
    },
    "de": {
        "canvas": "Zeichenseite",
        "document": "Neues Dokument",
        "kanban": "Neues Kanban",
        "gantt": "Neues Gantt",
        "latex": "Neues LaTeX",
        "database": "Neue Datenbank",
    },
    "zh-CN": {
        "canvas": "绘图页",
        "document": "新建文档",
        "kanban": "新建看板",
        "gantt": "新建甘特图",
        "latex": "新建 LaTeX",
        "database": "新建数据库",
    },
}


def default_pad_name(pad_type: str, locale: object = None) -> str:
    """Localised default display name for a freshly created pad."""
    names = PAD_DEFAULT_NAMES[normalize_locale(locale)]
    return names.get(pad_type, names["canvas"])


# Kanban column titles mirror the frontend's kanbanHint strings.
KANBAN_COLUMN_TITLES: dict[str, tuple[str, str, str]] = {
    "fr": ("À faire", "En cours", "Terminé"),
    "en": ("To do", "In progress", "Done"),
    "es": ("Por hacer", "En curso", "Terminado"),
    "de": ("Zu erledigen", "In Arbeit", "Fertig"),
    "zh-CN": ("待办", "进行中", "已完成"),
}


def kanban_column_titles(locale: object = None) -> tuple[str, str, str]:
    return KANBAN_COLUMN_TITLES[normalize_locale(locale)]


# Database defaults: column names plus the status cell value the
# legacy creation path seeds its two starter rows with.
DATABASE_DEFAULTS: dict[str, dict[str, str]] = {
    "fr": {"name": "Nom", "status": "Statut", "notes": "Notes", "todo": "À faire"},
    "en": {"name": "Name", "status": "Status", "notes": "Notes", "todo": "To do"},
    "es": {"name": "Nombre", "status": "Estado", "notes": "Notas", "todo": "Por hacer"},
    "de": {"name": "Name", "status": "Status", "notes": "Notizen", "todo": "Zu erledigen"},
    "zh-CN": {"name": "名称", "status": "状态", "notes": "备注", "todo": "待办"},
}


def database_defaults(locale: object = None) -> dict[str, str]:
    return dict(DATABASE_DEFAULTS[normalize_locale(locale)])


# ── Error detail catalogue ───────────────────────────────────────────
# Key: the literal as raised today (French or English). Value: the
# wording in the other error locales; a missing locale means "the
# key already is that language". Coverage is asserted by
# tests/test_i18n_backend.py, which re-inventories routers/ +
# application/ by AST so a new literal cannot silently ship
# untranslated.

ERROR_MESSAGES: dict[str, dict[str, str]] = {
    # Generic / framework / middleware
    "Not Found": {"fr": "Introuvable", "es": "No encontrado"},
    "Not found": {"fr": "Introuvable", "es": "No encontrado"},
    "Card already reviewed": {"fr": "Carte déjà révisée", "es": "Tarjeta ya revisada"},
    "Suggestion unavailable": {"fr": "Suggestion indisponible", "es": "Sugerencia no disponible"},
    "Review has changed": {"fr": "La revue a changé", "es": "La revisión ha cambiado"},
    "Review item not found": {"fr": "Élément de revue introuvable", "es": "Elemento de revisión no encontrado"},
    "Small Markdown notes only": {"fr": "Petites notes Markdown uniquement", "es": "Solo notas Markdown pequeñas"},
    "Method Not Allowed": {"fr": "Méthode non autorisée", "es": "Método no permitido"},
    "Public demo is read-only": {
        "fr": "La démo publique est en lecture seule",
        "es": "La demo pública es de solo lectura",
    },
    "Too many requests": {
        "fr": "Trop de requêtes, réessaie dans un instant",
        "es": "Demasiadas solicitudes, inténtalo de nuevo en un momento",
    },
    "Corps de requête trop volumineux": {
        "en": "Request body too large",
        "es": "Cuerpo de la solicitud demasiado grande",
    },
    "Admin privileges required": {
        "fr": "Privilèges administrateur requis",
        "es": "Se requieren privilegios de administrador",
    },
    "Session expired": {"fr": "Session expirée", "es": "Sesión caducada"},
    "Not authorized to comment on this pad": {
        "fr": "Tu n'es pas autorisé à commenter ce pad",
        "es": "No tienes permiso para comentar este pad",
    },
    "Only the pad owner or an admin can perform this operation": {
        "fr": "Seul le propriétaire du pad ou un admin peut faire cette opération",
        "es": "Solo el propietario del pad o un administrador puede realizar esta operación",
    },
    "Only the pad owner can delete this pad": {
        "fr": "Seul le propriétaire du pad peut supprimer ce pad",
        "es": "Solo el propietario del pad puede eliminar este pad",
    },
    "Limite d'utilisation IA atteinte. Réessayez plus tard.": {
        "en": "AI usage limit reached. Please try again later.",
        "es": "Límite de uso de IA alcanzado. Inténtalo más tarde.",
    },
    "Le moteur IA est occupé. Réessayez dans quelques instants.": {
        "en": "The AI engine is busy. Please try again in a few moments.",
        "es": "El motor de IA está ocupado. Inténtalo de nuevo en unos instantes.",
    },
    # Auth / account
    "Auth failed": {"fr": "Échec de l'authentification", "es": "Error de autenticación"},
    "Could not start authentication": {
        "fr": "Impossible de démarrer l'authentification",
        "es": "No se pudo iniciar la autenticación",
    },
    "Failed to refresh session": {
        "fr": "Échec du rafraîchissement de la session",
        "es": "No se pudo actualizar la sesión",
    },
    "Failed to retrieve online users": {
        "fr": "Échec de la récupération des utilisateurs en ligne",
        "es": "No se pudieron obtener los usuarios en línea",
    },
    "Failed to store session": {
        "fr": "Échec de l'enregistrement de la session",
        "es": "No se pudo guardar la sesión",
    },
    "Invalid session": {"fr": "Session invalide", "es": "Sesión no válida"},
    "No session found": {"fr": "Aucune session trouvée", "es": "No se encontró ninguna sesión"},
    "Not authenticated": {"fr": "Non authentifié", "es": "No autenticado"},
    "Reconnectez-vous à Alcove.": {
        "en": "Please sign in to Alcove again.",
        "es": "Vuelve a iniciar sesión en Alcove.",
    },
    "User not found": {"fr": "Utilisateur introuvable", "es": "Usuario no encontrado"},
    "Confirmation must be the account email, typed in full": {
        "fr": "La confirmation doit être l'e-mail du compte, saisi en entier",
        "es": "La confirmación debe ser el correo de la cuenta, escrito completo",
    },
    "Invalid email": {"fr": "E-mail invalide", "es": "Correo no válido"},
    "Invitation invalid or expired": {
        "fr": "Invitation invalide ou expirée",
        "es": "Invitación no válida o caducada",
    },
    "Invitation not found": {"fr": "Invitation introuvable", "es": "Invitación no encontrada"},
    "Invitation service not configured": {
        "fr": "Service d'invitation non configuré",
        "es": "Servicio de invitaciones no configurado",
    },
    "Pending request not found": {
        "fr": "Demande en attente introuvable",
        "es": "Solicitud pendiente no encontrada",
    },
    "Request not found": {"fr": "Demande introuvable", "es": "Solicitud no encontrada"},
    # Pads
    "Relations unavailable": {"fr": "Relations indisponibles", "es": "Relaciones no disponibles", "de": "Beziehungen nicht verfügbar", "zh-CN": "关联不可用"},
    "Relation refused": {"fr": "Relation refusée", "es": "Relación rechazada", "de": "Beziehung abgelehnt", "zh-CN": "关联被拒绝"},
    "Pad not found": {"fr": "Pad introuvable", "es": "Pad no encontrado"},
    "Pad introuvable": {"en": "Pad not found", "es": "Pad no encontrado"},
    "Pad not found in trash": {
        "fr": "Pad introuvable dans la corbeille",
        "es": "Pad no encontrado en la papelera",
    },
    "Version not found": {"fr": "Version introuvable", "es": "Versión no encontrada"},
    "Template not found": {"fr": "Modèle introuvable", "es": "Plantilla no encontrada"},
    "Failed to delete pad": {
        "fr": "Échec de la suppression du pad",
        "es": "No se pudo eliminar el pad",
    },
    "Pad creation result is invalid": {
        "fr": "Le résultat de la création du pad est invalide",
        "es": "El resultado de la creación del pad no es válido",
    },
    "The pad created by this request is no longer available": {
        "fr": "Le pad créé par cette requête n'est plus disponible",
        "es": "El pad creado por esta solicitud ya no está disponible",
    },
    "The pad was modified by another client": {
        "fr": "Le pad a été modifié par un autre client",
        "es": "El pad ha sido modificado por otro cliente",
    },
    "Not authorized to access this pad": {
        "fr": "Tu n'es pas autorisé à accéder à ce pad",
        "es": "No tienes permiso para acceder a este pad",
    },
    "Not authorized to write this pad": {
        "fr": "Tu n'es pas autorisé à modifier ce pad",
        "es": "No tienes permiso para modificar este pad",
    },
    "Cover busy": {"fr": "Couverture occupée", "es": "Portada ocupada"},
    "Cover not available": {"fr": "Couverture indisponible", "es": "Portada no disponible"},
    "Banner not available": {"fr": "Bannière indisponible", "es": "Banner no disponible"},
    "Cited summary is only available for document pads": {
        "fr": "Le résumé cité n'est disponible que pour les pads document",
        "es": "El resumen citado solo está disponible para pads de tipo documento",
    },
    "Summary version not found": {
        "fr": "Version de résumé introuvable",
        "es": "Versión del resumen no encontrada",
    },
    "Another summary was generated concurrently; retry": {
        "fr": "Un autre résumé a été généré en même temps ; réessaie",
        "es": "Se generó otro resumen al mismo tiempo; vuelve a intentarlo",
    },
    "Un export est déjà en cours, réessayez dans quelques instants": {
        "en": "An export is already in progress, please try again in a few moments",
        "es": "Ya hay una exportación en curso, inténtalo de nuevo en unos instantes",
    },
    "Une restauration est déjà en cours, réessayez dans quelques instants": {
        "en": "A restore is already in progress, please try again in a few moments",
        "es": "Ya hay una restauración en curso, inténtalo de nuevo en unos instantes",
    },
    "Archive trop volumineuse": {"en": "Archive too large", "es": "Archivo demasiado grande"},
    "Archive vide": {"en": "Empty archive", "es": "Archivo vacío"},
    "Échec de la restauration, rien n'a été écrit (rollback)": {
        "en": "Restore failed, nothing was written (rollback)",
        "es": "La restauración falló, no se escribió nada (rollback)",
    },
    "Invalid cursor": {"fr": "Curseur invalide", "es": "Cursor no válido"},
    "Invalid graph level": {
        "fr": "Niveau de graphe invalide",
        "es": "Nivel de grafo no válido",
        "de": "Ungültige Grafenebene",
        "zh-CN": "无效的图谱层级",
    },
    "Invalid graph theme": {
        "fr": "Thème de graphe invalide",
        "es": "Tema de grafo no válido",
        "de": "Ungültiges Grafenthema",
        "zh-CN": "无效的图谱主题",
    },
    "Theme not found": {
        "fr": "Thème introuvable",
        "es": "Tema no encontrado",
        "de": "Thema nicht gefunden",
        "zh-CN": "未找到该主题",
    },
    "invalid cursor": {"fr": "Curseur invalide", "es": "Cursor no válido"},
    "Invalid pad id": {"fr": "Identifiant de pad invalide", "es": "Identificador de pad no válido"},
    "Invalid pad id in ids": {
        "fr": "Identifiant de pad invalide dans ids",
        "es": "Identificador de pad no válido en ids",
    },
    "invalid pad_id": {"fr": "pad_id invalide", "es": "pad_id no válido"},
    "Invalid sort": {"fr": "Tri invalide", "es": "Orden no válido"},
    "Invalid status": {"fr": "Statut invalide", "es": "Estado no válido"},
    "Invalid verification filter": {"fr": "Filtre de vérification invalide", "es": "Filtro de verificación no válido"},
    "Too many pad ids (max 200)": {
        "fr": "Trop d'identifiants de pad (max 200)",
        "es": "Demasiados identificadores de pad (máx. 200)",
    },
    # Pad writes / validation
    "Pad data exceeds the 2 MB API limit": {
        "fr": "Les données du pad dépassent la limite API de 2 Mo",
        "es": "Los datos del pad superan el límite de la API de 2 MB",
    },
    "Initial content exceeds the 2 MB API limit": {
        "fr": "Le contenu initial dépasse la limite API de 2 Mo",
        "es": "El contenido inicial supera el límite de la API de 2 MB",
    },
    "Markdown exceeds the 2 MB API limit": {
        "fr": "Le Markdown dépasse la limite API de 2 Mo",
        "es": "El Markdown supera el límite de la API de 2 MB",
    },
    "Initial data is only supported for database, kanban, gantt and canvas pads": {
        "fr": "Les données initiales ne sont prises en charge que pour les pads base de données, kanban, gantt et dessin",
        "es": "Los datos iniciales solo se admiten para pads de base de datos, kanban, gantt y dibujo",
    },
    "Initial data must be an object": {
        "fr": "Les données initiales doivent être un objet",
        "es": "Los datos iniciales deben ser un objeto",
    },
    "data must be an object": {
        "fr": "data doit être un objet",
        "es": "data debe ser un objeto",
    },
    "Unsupported pad type": {"fr": "Type de pad non pris en charge", "es": "Tipo de pad no admitido"},
    "Unsupported pad metadata field": {
        "fr": "Champ de métadonnées de pad non pris en charge",
        "es": "Campo de metadatos de pad no admitido",
    },
    "At least one metadata field is required": {
        "fr": "Au moins un champ de métadonnées est requis",
        "es": "Se requiere al menos un campo de metadatos",
    },
    "display_name cannot be null": {
        "fr": "display_name ne peut pas être null",
        "es": "display_name no puede ser nulo",
    },
    "display_name must contain between 1 and 100 characters": {
        "fr": "display_name doit contenir entre 1 et 100 caractères",
        "es": "display_name debe tener entre 1 y 100 caracteres",
    },
    "folder must be 80 characters or fewer": {
        "fr": "folder doit faire 80 caractères ou moins",
        "es": "folder debe tener 80 caracteres o menos",
    },
    "source_url must be an http(s) URL of 2048 characters or fewer": {
        "fr": "source_url doit être une URL http(s) de 2048 caractères ou moins",
        "es": "source_url debe ser una URL http(s) de 2048 caracteres o menos",
    },
    "tags must be a list of at most 20 items": {
        "fr": "tags doit être une liste de 20 éléments au plus",
        "es": "tags debe ser una lista de 20 elementos como máximo",
    },
    # Tag control (#491)
    "Tag merge operation not found": {
        "fr": "Opération de fusion de tags introuvable",
        "es": "Operación de fusión de etiquetas no encontrada",
    },
    "Tag rule not found": {
        "fr": "Règle de tag introuvable",
        "es": "Regla de etiqueta no encontrada",
    },
    "Too many tags (max 20)": {
        "fr": "Trop de tags (20 maximum)",
        "es": "Demasiadas etiquetas (máximo 20)",
    },
    "match_value must be a non-empty string": {
        "fr": "match_value doit être une chaîne non vide",
        "es": "match_value debe ser una cadena no vacía",
    },
    "source_tag and target_tag must differ": {
        "fr": "source_tag et target_tag doivent être différents",
        "es": "source_tag y target_tag deben ser diferentes",
    },
    "tags_match must be 'any' or 'all'": {
        "fr": "tags_match doit valoir 'any' ou 'all'",
        "es": "tags_match debe ser 'any' o 'all'",
    },
    "theme must be 'light', 'dark', or null": {
        "fr": "theme doit valoir 'light', 'dark' ou null",
        "es": "theme debe ser 'light', 'dark' o nulo",
    },
    "workspace_id must be a workspace UUID": {
        "fr": "workspace_id doit être l'UUID d'un espace",
        "es": "workspace_id debe ser el UUID de un espacio",
    },
    "If-Match is required for pad writes": {
        "fr": "If-Match est requis pour modifier un pad",
        "es": "Se requiere If-Match para modificar un pad",
    },
    "If-Match is required to archive a pad": {
        "fr": "If-Match est requis pour archiver un pad",
        "es": "Se requiere If-Match para archivar un pad",
    },
    "Only the pad owner can archive this pad": {
        "fr": "Seul le propriétaire peut archiver ce pad",
        "es": "Solo el propietario puede archivar este pad",
    },
    "Pad history is restricted to the owner and admins": {
        "fr": "L'historique du pad est réservé au propriétaire et aux admins",
        "es": "El historial del pad está reservado al propietario y a los administradores",
    },
    "Pad not found in archive": {
        "fr": "Pad introuvable dans l'archive",
        "es": "Pad no encontrado en el archivo",
    },
    "Version not found": {
        "fr": "Version introuvable",
        "es": "Versión no encontrada",
    },
    "This version has no restorable data": {
        "fr": "Cette version n'a pas de données restaurables",
        "es": "Esta versión no tiene datos restaurables",
    },
    "Pad is not a Markdown document pad": {
        "fr": "Ce pad n'est pas un document Markdown",
        "es": "Este pad no es un documento Markdown",
    },
    "The pad changed on the server since base_hash; pull, merge locally, then push again": {
        "fr": "Le pad a changé sur le serveur depuis base_hash ; récupère, fusionne en local, puis renvoie",
        "es": "El pad cambió en el servidor desde base_hash; descarga, fusiona en local y vuelve a enviar",
    },
    "base_hash must be a lowercase hex SHA-256": {
        "fr": "base_hash doit être un SHA-256 hexadécimal en minuscules",
        "es": "base_hash debe ser un SHA-256 hexadecimal en minúsculas",
    },
    # Capture
    "capture destination content is not text": {
        "fr": "Le contenu du pad de destination de la capture n'est pas du texte",
        "es": "El contenido del pad de destino de la captura no es texto",
    },
    "capture destination must be a document pad": {
        "fr": "La destination de la capture doit être un pad document",
        "es": "El destino de la captura debe ser un pad documento",
    },
    "capture requires a url, text or screenshot": {
        "fr": "La capture requiert une URL, du texte ou une capture d'écran",
        "es": "La captura requiere una URL, texto o una captura de pantalla",
    },
    "capture section must not be empty": {
        "fr": "La section capturée ne doit pas être vide",
        "es": "La sección capturada no debe estar vacía",
    },
    "Invalid inbox page cursor": {
        "fr": "Curseur de page de la boîte de réception invalide",
        "es": "Cursor de página de la bandeja de entrada no válido",
    },
    "action must be 'approve' or 'reject'": {
        "fr": "action doit être 'approve' ou 'reject'",
        "es": "action debe ser 'approve' o 'reject'",
    },
    "invalid shared HTTP(S) URL": {
        "fr": "L’URL partagée doit être une adresse HTTP ou HTTPS valide sans identifiants",
        "es": "La URL compartida debe ser una dirección HTTP o HTTPS válida sin credenciales",
    },
    "share target only creates new text or link pads": {
        "fr": "Le partage permet uniquement de créer un nouveau pad à partir de texte ou d’un lien",
        "es": "Al compartir solo se puede crear un pad nuevo a partir de texto o de un enlace",
    },
    "shared content exceeds the capture limits": {
        "fr": "Le contenu partagé dépasse les limites de capture",
        "es": "El contenido compartido supera los límites de captura",
    },
    "unsupported shared content": {
        "fr": "Ce type de contenu partagé n’est pas pris en charge",
        "es": "Este tipo de contenido compartido no es compatible",
    },
    "kind must be selection, page, screenshot or note": {
        "fr": "kind doit valoir selection, page, screenshot ou note",
        "es": "kind debe ser selection, page, screenshot o note",
    },
    "screenshot bytes do not match the declared image type": {
        "fr": "Les octets de la capture d'écran ne correspondent pas au type d'image déclaré",
        "es": "Los bytes de la captura de pantalla no coinciden con el tipo de imagen declarado",
    },
    "screenshot exceeds the capture size limit": {
        "fr": "La capture d'écran dépasse la limite de taille de capture",
        "es": "La captura de pantalla supera el límite de tamaño de captura",
    },
    "screenshot is not valid base64": {
        "fr": "La capture d'écran n'est pas du base64 valide",
        "es": "La captura de pantalla no es base64 válido",
    },
    "screenshot must be a png/jpeg/webp base64 data URL": {
        "fr": "La capture d'écran doit être une data URL base64 png/jpeg/webp",
        "es": "La captura de pantalla debe ser una data URL base64 png/jpeg/webp",
    },
    "text exceeds the capture size limit": {
        "fr": "Le texte dépasse la limite de taille de capture",
        "es": "El texto supera el límite de tamaño de captura",
    },
    "url must be 2048 characters or fewer": {
        "fr": "url doit faire 2048 caractères ou moins",
        "es": "url debe tener 2048 caracteres o menos",
    },
    "url must be an http(s) URL": {
        "fr": "url doit être une URL http(s)",
        "es": "url debe ser una URL http(s)",
    },
    # Idempotency
    "An identical mutation is already in progress; retry with the same idempotency key in a few seconds": {
        "fr": "Une mutation identique est déjà en cours ; réessaie avec la même clé d'idempotence dans quelques secondes",
        "es": "Ya hay una mutación idéntica en curso; reinténtalo con la misma clave de idempotencia en unos segundos",
    },
    "Idempotency key must contain between 1 and 200 characters": {
        "fr": "La clé d'idempotence doit contenir entre 1 et 200 caractères",
        "es": "La clave de idempotencia debe tener entre 1 y 200 caracteres",
    },
    "Idempotency key was already used with a different request": {
        "fr": "Cette clé d'idempotence a déjà servi pour une autre requête",
        "es": "Esta clave de idempotencia ya se usó con otra solicitud",
    },
    # Comments
    "A display name is required to comment as a guest": {
        "fr": "Un nom d'affichage est requis pour commenter en invité",
        "es": "Se requiere un nombre visible para comentar como invitado",
    },
    "Anchor offsets are invalid": {
        "fr": "Les positions de l'ancre sont invalides",
        "es": "Las posiciones del ancla no son válidas",
    },
    "Anchor offsets are required with a quote": {
        "fr": "Les positions de l'ancre sont requises avec une citation",
        "es": "Las posiciones del ancla son obligatorias con una cita",
    },
    "Anchor quote is empty": {"fr": "La citation d'ancrage est vide", "es": "La cita de anclaje está vacía"},
    "Anchor span is too large for its quote": {
        "fr": "L'étendue de l'ancre est trop grande pour sa citation",
        "es": "El tramo del ancla es demasiado grande para su cita",
    },
    "Comment body is empty": {"fr": "Le commentaire est vide", "es": "El comentario está vacío"},
    "Comment not found": {"fr": "Commentaire introuvable", "es": "Comentario no encontrado"},
    "Deleted comments cannot be edited": {
        "fr": "Un commentaire supprimé ne peut pas être modifié",
        "es": "Un comentario eliminado no se puede editar",
    },
    "Mentioned user has no access to this pad": {
        "fr": "L'utilisateur mentionné n'a pas accès à ce pad",
        "es": "El usuario mencionado no tiene acceso a este pad",
    },
    "Only a thread root can be resolved": {
        "fr": "Seule la racine d'un fil peut être résolue",
        "es": "Solo se puede resolver la raíz de un hilo",
    },
    "Only pad commenters, editors, admins and the owner can comment": {
        "fr": "Seuls les commentateurs, éditeurs, admins et le propriétaire du pad peuvent commenter",
        "es": "Solo los comentaristas, editores, administradores y el propietario del pad pueden comentar",
    },
    "Only the author can retract a highlight": {
        "fr": "Seul l’auteur peut retirer un surlignage",
        "es": "Solo el autor puede quitar un resaltado",
    },
    "Highlight limit reached": {
        "fr": "Limite de surlignages atteinte",
        "es": "Se alcanzó el límite de resaltados",
    },
    "Highlight not found": {
        "fr": "Surlignage introuvable",
        "es": "No se encontró el resaltado",
    },
    "Invalid selection": {
        "fr": "Sélection non valide",
        "es": "Selección no válida",
    },
    "Only the author can delete this comment": {
        "fr": "Seul l'auteur peut supprimer ce commentaire",
        "es": "Solo el autor puede eliminar este comentario",
    },
    "Only the author can edit this comment": {
        "fr": "Seul l'auteur peut modifier ce commentaire",
        "es": "Solo el autor puede editar este comentario",
    },
    "Only the thread author or someone who can edit this pad can resolve this thread": {
        "fr": "Seul l'auteur du fil ou une personne pouvant modifier ce pad peut résoudre ce fil",
        "es": "Solo el autor del hilo o alguien que pueda editar este pad puede resolver este hilo",
    },
    "This guest link is read-only; commenting needs a commenter link": {
        "fr": "Ce lien invité est en lecture seule ; commenter demande un lien commentateur",
        "es": "Este enlace de invitado es de solo lectura; comentar requiere un enlace de comentarista",
    },
    # Sharing / membership / workspaces / folders
    "A share link targets exactly one pad or folder": {
        "fr": "Un lien de partage vise exactement un pad ou un dossier",
        "es": "Un enlace para compartir apunta a exactamente un pad o una carpeta",
    },
    "List links for exactly one pad or folder": {
        "fr": "Liste les liens d'exactement un pad ou un dossier",
        "es": "Lista los enlaces de exactamente un pad o una carpeta",
    },
    "Share link not found": {"fr": "Lien de partage introuvable", "es": "Enlace para compartir no encontrado"},
    "Share link role must be 'viewer' or 'commenter'": {
        "fr": "Le rôle du lien de partage doit être 'viewer' ou 'commenter'",
        "es": "El rol del enlace para compartir debe ser 'viewer' o 'commenter'",
    },
    "Folder name is required": {"fr": "Un nom de dossier est requis", "es": "Se requiere un nombre de carpeta"},
    "Folder name must be 1-80 characters": {
        "fr": "Le nom du dossier doit faire entre 1 et 80 caractères",
        "es": "El nombre de la carpeta debe tener entre 1 y 80 caracteres",
    },
    "Folder not found": {"fr": "Dossier introuvable", "es": "Carpeta no encontrada"},
    "Concept label is required": {
        "fr": "Un libellé de concept est requis",
        "es": "Se requiere una etiqueta de concepto",
    },
    "Concept not found": {"fr": "Concept introuvable", "es": "Concepto no encontrado"},
    "Invalid sharing policy": {"fr": "Politique de partage invalide", "es": "Política de uso compartido no válida"},
    "No user with that username or email": {
        "fr": "Aucun utilisateur avec ce nom d'utilisateur ou cet e-mail",
        "es": "Ningún usuario con ese nombre de usuario o correo",
    },
    "Only the folder owner or a folder admin can manage sharing": {
        "fr": "Seul le propriétaire du dossier ou un admin du dossier peut gérer le partage",
        "es": "Solo el propietario de la carpeta o un administrador de la carpeta puede gestionar el uso compartido",
    },
    "Only the owner can grant the admin role": {
        "fr": "Seul le propriétaire peut accorder le rôle admin",
        "es": "Solo el propietario puede conceder el rol de administrador",
    },
    "Only the owner can manage admin members": {
        "fr": "Seul le propriétaire peut gérer les membres admins",
        "es": "Solo el propietario puede gestionar a los miembros administradores",
    },
    "Only the owner can remove admin members": {
        "fr": "Seul le propriétaire peut retirer les membres admins",
        "es": "Solo el propietario puede retirar a los miembros administradores",
    },
    "Only the pad owner or an admin can manage sharing": {
        "fr": "Seul le propriétaire du pad ou un admin peut gérer le partage",
        "es": "Solo el propietario del pad o un administrador puede gestionar el uso compartido",
    },
    "Role must be admin, editor or viewer": {
        "fr": "Le rôle doit être admin, editor ou viewer",
        "es": "El rol debe ser admin, editor o viewer",
    },
    "Role must be one of 'viewer', 'commenter', 'editor', 'admin'": {
        "fr": "Le rôle doit être l'un de 'viewer', 'commenter', 'editor', 'admin'",
        "es": "El rol debe ser uno de 'viewer', 'commenter', 'editor', 'admin'",
    },
    "The default workspace cannot be deleted": {
        "fr": "L'espace par défaut ne peut pas être supprimé",
        "es": "El espacio predeterminado no se puede eliminar",
    },
    "The folder owner already has full access": {
        "fr": "Le propriétaire du dossier a déjà un accès complet",
        "es": "El propietario de la carpeta ya tiene acceso completo",
    },
    "The owner cannot leave or be removed": {
        "fr": "Le propriétaire ne peut ni partir ni être retiré",
        "es": "El propietario no puede irse ni ser retirado",
    },
    "The owner role cannot be changed": {
        "fr": "Le rôle de propriétaire ne peut pas être changé",
        "es": "El rol de propietario no se puede cambiar",
    },
    "The pad owner already has the owner role": {
        "fr": "Le propriétaire du pad a déjà le rôle de propriétaire",
        "es": "El propietario del pad ya tiene el rol de propietario",
    },
    "The pad owner cannot be removed": {
        "fr": "Le propriétaire du pad ne peut pas être retiré",
        "es": "El propietario del pad no puede ser retirado",
    },
    "User is already a member": {"fr": "L'utilisateur est déjà membre", "es": "El usuario ya es miembro"},
    "Member not found": {"fr": "Membre introuvable", "es": "Miembro no encontrado"},
    "Workspace name must not be blank": {
        "fr": "Le nom de l'espace ne doit pas être vide",
        "es": "El nombre del espacio no debe estar vacío",
    },
    "Workspace not found": {"fr": "Espace introuvable", "es": "Espacio no encontrado"},
    "Espace introuvable.": {"en": "Workspace not found.", "es": "Espacio no encontrado."},
    "expires_at must be in the future": {
        "fr": "expires_at doit être dans le futur",
        "es": "expires_at debe estar en el futuro",
    },
    "identity is required": {"fr": "Une identité est requise", "es": "Se requiere una identidad"},
    "Coder user not found": {"fr": "Utilisateur Coder introuvable", "es": "Usuario de Coder no encontrado"},
    "Coder username not found": {
        "fr": "Nom d'utilisateur Coder introuvable",
        "es": "Nombre de usuario de Coder no encontrado",
    },
    "Coder workspace not found": {"fr": "Espace Coder introuvable", "es": "Espacio de Coder no encontrado"},
    # Review / notifications
    "Card not found": {"fr": "Carte introuvable", "es": "Tarjeta no encontrada"},
    "Notification not found": {"fr": "Notification introuvable", "es": "Notificación no encontrada"},
    # MCP keys / webhooks / journal
    "Cette connexion est révoquée.": {
        "en": "This connection is revoked.",
        "es": "Esta conexión está revocada.",
    },
    "Connexion introuvable.": {"en": "Connection not found.", "es": "Conexión no encontrada."},
    "Révoquez une connexion inutilisée avant d’en créer une autre (limite : 20).": {
        "en": "Revoke an unused connection before creating another one (limit: 20).",
        "es": "Revoca una conexión sin usar antes de crear otra (límite: 20).",
    },
    "MCP OAuth configuration unavailable": {
        "fr": "Configuration OAuth MCP indisponible",
        "es": "Configuración OAuth de MCP no disponible",
    },
    "MCP OAuth is not enabled": {"fr": "OAuth MCP n'est pas activé", "es": "OAuth de MCP no está activado"},
    "Donnez un nom au webhook.": {"en": "Give the webhook a name.", "es": "Ponle un nombre al webhook."},
    "Webhook introuvable.": {"en": "Webhook not found.", "es": "Webhook no encontrado."},
    # Followed sources (#506)
    "Source introuvable.": {"en": "Source not found.", "es": "Fuente no encontrada."},
    "Entrée introuvable.": {"en": "Entry not found.", "es": "Entrada no encontrada."},
    "Compte introuvable.": {"en": "Account not found.", "es": "Cuenta no encontrada."},
    "Activez la source avant de la vérifier.": {
        "en": "Enable the source before checking it.",
        "es": "Activa la fuente antes de comprobarla.",
    },
    "url doit être une URL http(s).": {
        "en": "url must be an http(s) URL.",
        "es": "url debe ser una URL http(s).",
    },
    "Cette entrée a déjà été capturée.": {
        "en": "This entry has already been captured.",
        "es": "Esta entrada ya ha sido capturada.",
    },
    "Cette entrée est un doublon : elle existe déjà dans votre bibliothèque.": {
        "en": "This entry is a duplicate: it already exists in your library.",
        "es": "Esta entrada es un duplicado: ya existe en tu biblioteca.",
    },
    "Cette entrée n'a pas de lien capturable.": {
        "en": "This entry has no capturable link.",
        "es": "Esta entrada no tiene un enlace capturable.",
    },
    "Format inconnu (json ou csv).": {
        "en": "Unknown format (json or csv).",
        "es": "Formato desconocido (json o csv).",
    },
    "Résultat inconnu.": {"en": "Unknown result.", "es": "Resultado desconocido."},
    "Type de clé inconnu.": {"en": "Unknown key type.", "es": "Tipo de clave desconocido."},
    # Pinned saved views (#541)
    "Vue introuvable.": {"en": "View not found.", "es": "Vista no encontrada."},
    "filters doit être un objet.": {
        "en": "filters must be an object.",
        "es": "filters debe ser un objeto.",
    },
    "workspace_id invalide.": {"en": "Invalid workspace_id.", "es": "workspace_id no válido."},
    "pad_type invalide.": {"en": "Invalid pad_type.", "es": "pad_type no válido."},
    "status invalide.": {"en": "Invalid status.", "es": "status no válido."},
    "verification invalide.": {"en": "Invalid verification.", "es": "verification no válido."},
    "sort invalide.": {"en": "Invalid sort.", "es": "sort no válido."},
    "tags_match doit être 'any' ou 'all'.": {
        "en": "tags_match must be 'any' or 'all'.",
        "es": "tags_match debe ser 'any' o 'all'.",
    },
    # Ops / diagnostics
    "Diagnostic bundle refused by the secret-leak guard; nothing was emitted": {
        "fr": "Paquet de diagnostic refusé par le garde anti-fuite de secrets ; rien n'a été émis",
        "es": "Paquete de diagnóstico rechazado por la protección contra fugas de secretos; no se emitió nada",
    },
    "Invalid metrics token": {"fr": "Jeton de métriques invalide", "es": "Token de métricas no válido"},
    "Session store unavailable": {
        "fr": "Stockage des sessions indisponible",
        "es": "Almacén de sesiones no disponible",
    },
    # AI / chat / research
    "Conversation introuvable": {"en": "Conversation not found", "es": "Conversación no encontrada"},
    "Réponse introuvable": {"en": "Answer not found", "es": "Respuesta no encontrada"},
    "Could not create memory pad": {
        "fr": "Impossible de créer le pad mémoire",
        "es": "No se pudo crear el pad de memoria",
    },
    "op must be append | replace_section | replace": {
        "fr": "op doit valoir append | replace_section | replace",
        "es": "op debe ser append | replace_section | replace",
    },
    "query_embedding must contain finite numbers": {
        "fr": "query_embedding doit contenir des nombres finis",
        "es": "query_embedding debe contener números finitos",
    },
    "Content-Length invalide": {"en": "Invalid Content-Length", "es": "Content-Length no válido"},
    "Contexte IA trop volumineux": {"en": "AI context too large", "es": "Contexto de IA demasiado grande"},
    "Corps JSON invalide": {"en": "Invalid JSON body", "es": "Cuerpo JSON no válido"},
    "Nombre de messages IA invalide ou excessif": {
        "en": "Invalid or excessive number of AI messages",
        "es": "Número de mensajes de IA no válido o excesivo",
    },
    "Requête IA trop volumineuse": {"en": "AI request too large", "es": "Solicitud de IA demasiado grande"},
    "Texte d'embedding trop volumineux": {
        "en": "Embedding text too large",
        "es": "Texto de embedding demasiado grande",
    },
    "Sujet de recherche requis": {"en": "Research topic required", "es": "Tema de investigación requerido"},
    "Document LaTeX trop volumineux": {
        "en": "LaTeX document too large",
        "es": "Documento LaTeX demasiado grande",
    },
    # Ingest / files / URLs
    "Aucun texte extractible (PDF probablement scanné — l'OCR n'est pas géré ici).": {
        "en": "No extractable text (the PDF is probably scanned — OCR is not handled here).",
        "es": "Sin texto extraíble (el PDF probablemente está escaneado; el OCR no se gestiona aquí).",
    },
    "Aucun texte extractible du PDF (probablement scanné — OCR non géré).": {
        "en": "No extractable text in the PDF (probably scanned — OCR not handled).",
        "es": "Sin texto extraíble en el PDF (probablemente escaneado; OCR no gestionado).",
    },
    "Le fichier ne contient pas de texte extractible.": {
        "en": "The file contains no extractable text.",
        "es": "El archivo no contiene texto extraíble.",
    },
    "Espace disque insuffisant pour cet import, réessaie plus tard": {
        "en": "Not enough disk space for this import, please try again later",
        "es": "Espacio en disco insuficiente para esta importación, inténtalo más tarde",
    },
    "Fichier audio vide": {"en": "Empty audio file", "es": "Archivo de audio vacío"},
    "Fichier trop volumineux": {"en": "File too large", "es": "Archivo demasiado grande"},
    "Fichier vide": {"en": "Empty file", "es": "Archivo vacío"},
    "Expected unique headers including url or link": {
        "fr": "Les en-têtes doivent être uniques et inclure une colonne url ou link.",
        "es": "Los encabezados deben ser únicos e incluir una columna url o link.",
    },
    "Invalid UTF-8 CSV": {"fr": "Fichier CSV UTF-8 invalide", "es": "Archivo CSV UTF-8 no válido"},
    "Maximum 1 MiB": {"fr": "1 Mio maximum", "es": "Máximo 1 MiB"},
    "Maximum 500 records": {"fr": "500 enregistrements maximum", "es": "Máximo 500 registros"},
    "Flux podcast illisible ou sans épisode audio.": {
        "en": "Unreadable podcast feed or no audio episode.",
        "es": "Fuente de podcast ilegible o sin episodio de audio.",
    },
    "Fournir un fichier PDF ou une URL": {
        "en": "Provide a PDF file or a URL",
        "es": "Proporciona un archivo PDF o una URL",
    },
    "PDF introuvable": {"en": "PDF not found", "es": "PDF no encontrado"},
    "Réponse Reddit inattendue.": {"en": "Unexpected Reddit response.", "es": "Respuesta inesperada de Reddit."},
    "Transcription vide": {"en": "Empty transcription", "es": "Transcripción vacía"},
    "URL YouTube attendue": {"en": "YouTube URL expected", "es": "Se esperaba una URL de YouTube"},
    "URL http(s) attendue": {"en": "http(s) URL expected", "es": "Se esperaba una URL http(s)"},
    "URL invalide (http/https uniquement)": {
        "en": "Invalid URL (http/https only)",
        "es": "URL no válida (solo http/https)",
    },
    "URL ni audio direct ni flux podcast RSS. Colle le lien du fichier audio (.mp3, .m4a…) ou du flux RSS du podcast.": {
        "en": "URL is neither direct audio nor an RSS podcast feed. Paste the audio file link (.mp3, .m4a…) or the podcast RSS feed.",
        "es": "La URL no es audio directo ni una fuente RSS de podcast. Pega el enlace del archivo de audio (.mp3, .m4a…) o de la fuente RSS del podcast.",
    },
    "faster-whisper n'est pas installé (pip install faster-whisper).": {
        "en": "faster-whisper is not installed (pip install faster-whisper).",
        "es": "faster-whisper no está instalado (pip install faster-whisper).",
    },
    # Public-URL fetch guard (services/public_http.py)
    "URL publique http/https attendue": {
        "en": "Public http/https URL expected",
        "es": "Se esperaba una URL pública http/https",
    },
    "Les identifiants intégrés à l'URL sont interdits": {
        "en": "Credentials embedded in the URL are forbidden",
        "es": "Las credenciales integradas en la URL están prohibidas",
    },
    "Port invalide dans l'URL": {"en": "Invalid port in the URL", "es": "Puerto no válido en la URL"},
    "Port sortant interdit (80/443 uniquement par défaut)": {
        "en": "Outbound port forbidden (80/443 only by default)",
        "es": "Puerto saliente prohibido (solo 80/443 por defecto)",
    },
    "Nom d'hôte invalide": {"en": "Invalid host name", "es": "Nombre de host no válido"},
    "Nom d'hôte introuvable": {"en": "Host name not found", "es": "Nombre de host no encontrado"},
    "Réponse DNS invalide": {"en": "Invalid DNS response", "es": "Respuesta DNS no válida"},
    "Les adresses réseau privées ou locales sont interdites": {
        "en": "Private or local network addresses are forbidden",
        "es": "Las direcciones de red privadas o locales están prohibidas",
    },
    "Délai dépassé en récupérant l'URL": {
        "en": "Timed out while fetching the URL",
        "es": "Tiempo de espera agotado al recuperar la URL",
    },
    "Réponse HTTP invalide": {"en": "Invalid HTTP response", "es": "Respuesta HTTP no válida"},
    "Réponse HTTP invalide (en-tête)": {
        "en": "Invalid HTTP response (header)",
        "es": "Respuesta HTTP no válida (cabecera)",
    },
    "Réponse HTTP invalide (en-têtes trop gros)": {
        "en": "Invalid HTTP response (headers too large)",
        "es": "Respuesta HTTP no válida (cabeceras demasiado grandes)",
    },
    "Réponse HTTP invalide (chunked)": {
        "en": "Invalid HTTP response (chunked)",
        "es": "Respuesta HTTP no válida (chunked)",
    },
    "Réponse HTTP invalide (Content-Length)": {
        "en": "Invalid HTTP response (Content-Length)",
        "es": "Respuesta HTTP no válida (Content-Length)",
    },
    "Réponse HTTP tronquée": {"en": "Truncated HTTP response", "es": "Respuesta HTTP truncada"},
    "Réponse distante trop volumineuse": {
        "en": "Remote response too large",
        "es": "Respuesta remota demasiado grande",
    },
    "Réponse HTTP illisible (décompression)": {
        "en": "Unreadable HTTP response (decompression)",
        "es": "Respuesta HTTP ilegible (descompresión)",
    },
    "Redirection HTTP invalide": {"en": "Invalid HTTP redirect", "es": "Redirección HTTP no válida"},
    "Trop de redirections HTTP": {"en": "Too many HTTP redirects", "es": "Demasiadas redirecciones HTTP"},
    "En-tête de requête invalide": {"en": "Invalid request header", "es": "Cabecera de solicitud no válida"},
    # Synchronized blocks (#464)
    "title must contain between 1 and 100 characters": {
        "fr": "Le titre doit contenir entre 1 et 100 caractères",
        "es": "El título debe tener entre 1 y 100 caracteres",
    },
    "a sync block cannot embed itself": {
        "fr": "Un bloc synchronisé ne peut pas s'embarquer lui-même",
        "es": "Un bloque sincronizado no puede incrustarse a sí mismo",
    },
    "Sync block not found": {
        "fr": "Bloc synchronisé introuvable",
        "es": "Bloque sincronizado no encontrado",
    },
    "Not authorized to write this sync block": {
        "fr": "Tu n'es pas autorisé à modifier ce bloc synchronisé",
        "es": "No tienes permiso para modificar este bloque sincronizado",
    },
    "The sync block was modified by another session": {
        "fr": "Le bloc synchronisé a été modifié par une autre session",
        "es": "El bloque sincronizado fue modificado por otra sesión",
    },
    "Invalid regex": {"fr": "Expression régulière invalide", "es": "Expresión regular no válida"},
    "Nested regex quantifiers are forbidden": {
        "fr": "Les quantificateurs regex imbriqués sont interdits",
        "es": "Los cuantificadores regex anidados están prohibidos",
    },
    "Regex lookaround and backreferences are forbidden": {
        "fr": "Les lookarounds et rétro-références regex sont interdits",
        "es": "Las anticipaciones y retro-referencias regex están prohibidas",
    },
    "regex_timeout": {
        "fr": "Le comptage regex a dépassé le délai maximal",
        "es": "El recuento regex superó el plazo máximo",
    },

    "Folder changed during export, retry": {
        "fr": "Le dossier a changé pendant l'export, réessaie",
        "es": "La carpeta cambió durante la exportación, inténtalo de nuevo",
    },
    # Folder compiler (#500)
    "Plan must have at least one section": {
        "fr": "Le plan doit comporter au moins une section",
        "es": "El plan debe tener al menos una sección",
    },
    "Compilation version not found": {
        "fr": "Version de compilation introuvable",
        "es": "Versión de compilación no encontrada",
    },
    "Another compilation was generated concurrently; retry": {
        "fr": "Une autre compilation a été générée en parallèle, réessaie",
        "es": "Se generó otra compilación en paralelo, inténtalo de nuevo",
    },
    # Gallery templates via MCP (#469)
    "Invalid template parameters": {
        "fr": "Paramètres de modèle invalides",
        "es": "Parámetros de plantilla no válidos",
    },
    # Structured imports: DOCX / PDF / Confluence (#468)
    "Maximum 20 MiB": {"fr": "20 Mio maximum", "es": "Máximo 20 MiB"},
    "Maximum 40 MiB": {"fr": "40 Mio maximum", "es": "Máximo 40 MiB"},
    "Fichier DOCX trop volumineux (maximum 20 Mio)": {
        "en": "File too large (maximum 20 MiB)",
        "es": "Archivo demasiado grande (máximo 20 MiB)",
    },
    "Fichier DOCX invalide (pas une archive ZIP)": {
        "en": "Invalid file (not a ZIP archive)",
        "es": "Archivo no válido (no es un archivo ZIP)",
    },
    "Fichier DOCX invalide ou corrompu": {
        "en": "Invalid or corrupted file",
        "es": "Archivo no válido o dañado",
    },
    "document.xml trop volumineux": {
        "en": "document.xml too large",
        "es": "document.xml demasiado grande",
    },
    "DOCX invalide : corps de document absent": {
        "en": "Invalid DOCX: document body missing",
        "es": "DOCX no válido: falta el cuerpo del documento",
    },
    "DOCX invalide : word/document.xml absent": {
        "en": "Invalid DOCX: word/document.xml missing",
        "es": "DOCX no válido: falta word/document.xml",
    },
    "document.xml illisible (XML invalide)": {
        "en": "document.xml unreadable (invalid XML)",
        "es": "document.xml ilegible (XML no válido)",
    },
    "Document converti trop volumineux pour un pad (1,9 M caractères maximum)": {
        "en": "Converted document too large for a pad (1.9M characters maximum)",
        "es": "Documento convertido demasiado grande para un pad (máximo 1,9 M de caracteres)",
    },
    "Document trop long (plus de 20 000 paragraphes)": {
        "en": "Document too long (more than 20,000 paragraphs)",
        "es": "Documento demasiado largo (más de 20 000 párrafos)",
    },
    "Fichier PDF trop volumineux (maximum 20 Mio)": {
        "en": "File too large (maximum 20 MiB)",
        "es": "Archivo demasiado grande (máximo 20 MiB)",
    },
    "Fichier PDF invalide (en-tête %PDF manquant)": {
        "en": "Invalid file (missing %PDF header)",
        "es": "Archivo no válido (falta la cabecera %PDF)",
    },
    "PDF protégé par mot de passe non pris en charge": {
        "en": "Password-protected PDF not supported",
        "es": "PDF protegido por contraseña no compatible",
    },
    "Fichier PDF invalide ou corrompu": {
        "en": "Invalid or corrupted file",
        "es": "Archivo no válido o dañado",
    },
    "PDF converti trop volumineux pour un pad (1,9 M caractères maximum)": {
        "en": "Converted PDF too large for a pad (1.9M characters maximum)",
        "es": "PDF convertido demasiado grande para un pad (máximo 1,9 M de caracteres)",
    },
    "Archive Confluence trop volumineuse (maximum 40 Mio)": {
        "en": "Archive too large (maximum 40 MiB)",
        "es": "Archivo demasiado grande (máximo 40 MiB)",
    },
    "Archive Confluence invalide (pas une archive ZIP)": {
        "en": "Invalid archive (not a ZIP archive)",
        "es": "Archivo no válido (no es un archivo ZIP)",
    },
    "Page HTML trop complexe (plus de 100 000 éléments)": {
        "en": "HTML page too complex (more than 100,000 elements)",
        "es": "Página HTML demasiado compleja (más de 100 000 elementos)",
    },
    "Archive Confluence invalide ou corrompue": {
        "en": "Invalid or corrupted archive",
        "es": "Archivo no válido o dañado",
    },
    "Archive Confluence : aucune page HTML trouvée": {
        "en": "Archive: no HTML page found",
        "es": "Archivo: no se encontró ninguna página HTML",
    },
}

# Frequent f-string shapes: (anchored regex, {locale: replacement}).
# Replacements use \g<1> group references; a missing locale means
# the pattern already is that language.
ERROR_PATTERNS: list[tuple[re.Pattern, dict[str, str]]] = [
    (re.compile(r"(?s)^Anchor quote exceeds (.+) characters$"), {
        "fr": r"La citation d'ancrage dépasse \g<1> caractères",
        "es": r"La cita de anclaje supera los \g<1> caracteres",
    }),
    (re.compile(r"(?s)^At most (.+) pad ids per previews request$"), {
        "fr": r"Au plus \g<1> identifiants de pad par requête d'aperçus",
        "es": r"Como máximo \g<1> identificadores de pad por solicitud de vistas previas",
    }),
    (re.compile(r"(?s)^At most (.+) plan sections$"), {
        "fr": r"Au plus \g<1> sections de plan",
        "es": r"Como máximo \g<1> secciones de plan",
    }),
    (re.compile(
        r"(?s)^Attachment validation failed; nothing was written\. "
        r"Supported attachments are base64 data URIs of at most (.+) "
        r"decoded bytes with a MIME type in (.+)\.$"
    ), {
        "fr": r"Échec de la validation des pièces jointes ; rien n'a été écrit. Les pièces jointes prises en charge sont des data URI base64 de \g<1> octets décodés au plus, avec un type MIME parmi \g<2>.",
        "es": r"La validación de los adjuntos falló; no se escribió nada. Los adjuntos admitidos son data URI base64 de \g<1> bytes decodificados como máximo, con un tipo MIME entre \g<2>.",
    }),
    (re.compile(r"(?s)^Comment body exceeds (.+) characters$"), {
        "fr": r"Le commentaire dépasse \g<1> caractères",
        "es": r"El comentario supera los \g<1> caracteres",
    }),
    (re.compile(r"(?s)^Failed to add user to whitelist: (.+)$"), {
        "fr": r"Échec de l'ajout de l'utilisateur à la liste blanche : \g<1>",
        "es": r"No se pudo añadir el usuario a la lista blanca: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to create new pad: (.+)$"), {
        "fr": r"Échec de la création du pad : \g<1>",
        "es": r"No se pudo crear el pad: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to delete pad: (.+)$"), {
        "fr": r"Échec de la suppression du pad : \g<1>",
        "es": r"No se pudo eliminar el pad: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to get pad: (.+)$"), {
        "fr": r"Échec de la récupération du pad : \g<1>",
        "es": r"No se pudo obtener el pad: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to remove pad from open pads: (.+)$"), {
        "fr": r"Échec du retrait du pad des pads ouverts : \g<1>",
        "es": r"No se pudo retirar el pad de los pads abiertos: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to remove user from whitelist: (.+)$"), {
        "fr": r"Échec du retrait de l'utilisateur de la liste blanche : \g<1>",
        "es": r"No se pudo retirar el usuario de la lista blanca: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to rename pad: (.+)$"), {
        "fr": r"Échec du renommage du pad : \g<1>",
        "es": r"No se pudo renombrar el pad: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to update sharing policy: (.+)$"), {
        "fr": r"Échec de la mise à jour de la politique de partage : \g<1>",
        "es": r"No se pudo actualizar la política de uso compartido: \g<1>",
    }),
    (re.compile(r"(?s)^Failed to update theme: (.+)$"), {
        "fr": r"Échec de la mise à jour du thème : \g<1>",
        "es": r"No se pudo actualizar el tema: \g<1>",
    }),
    (re.compile(r"(?s)^Fichier trop volumineux \(max (.+) Mo\)\.$"), {
        "en": r"File too large (max \g<1> MB).",
        "es": r"Archivo demasiado grande (máx. \g<1> MB).",
    }),
    (re.compile(r'(?s)^Folder "(.+)" already exists$'), {
        "fr": r'Le dossier "\g<1>" existe déjà',
        "es": r'La carpeta "\g<1>" ya existe',
    }),
    (re.compile(r"(?s)^Folder name must be at most (.+) characters$"), {
        "fr": r"Le nom du dossier doit faire \g<1> caractères au plus",
        "es": r"El nombre de la carpeta debe tener \g<1> caracteres como máximo",
    }),
    (re.compile(r"(?s)^Concept label must be at most (.+) characters$"), {
        "fr": r"Le libellé du concept doit faire \g<1> caractères au plus",
        "es": r"La etiqueta del concepto debe tener \g<1> caracteres como máximo",
    }),
    (re.compile(r"(?s)^At most (.+) hidden concepts per folder$"), {
        "fr": r"\g<1> concepts masqués au plus par dossier",
        "es": r"Como máximo \g<1> conceptos ocultos por carpeta",
    }),
    # Longer shape first: the short one would also match it.
    (re.compile(r"(?s)^Format non supporté : (.+)\. Formats acceptés : PDF, (.+)\.$"), {
        "en": r"Unsupported format: \g<1>. Accepted formats: PDF, \g<2>.",
        "es": r"Formato no admitido: \g<1>. Formatos aceptados: PDF, \g<2>.",
    }),
    (re.compile(r"(?s)^Format non supporté : (.+)$"), {
        "en": r"Unsupported format: \g<1>",
        "es": r"Formato no admitido: \g<1>",
    }),
    (re.compile(r"(?s)^Graph pin limit reached \((.+) per scope\)$"), {
        "fr": r"Limite de positions épinglées du graphe atteinte (\g<1> par portée)",
        "es": r"Límite de posiciones fijadas del grafo alcanzado (\g<1> por ámbito)",
        "de": r"Limit angehefteter Graphpositionen erreicht (\g<1> pro Bereich)",
        "zh-CN": r"已达到图谱固定位置上限（每个范围 \g<1> 个）",
    }),
    (re.compile(r"(?s)^Graph theme pin limit reached \((.+) per scope\)$"), {
        "fr": r"Limite de thèmes épinglés du graphe atteinte (\g<1> par portée)",
        "es": r"Límite de temas fijados del grafo alcanzado (\g<1> por ámbito)",
        "de": r"Limit angehefteter Grafenthemen erreicht (\g<1> pro Bereich)",
        "zh-CN": r"已达到图谱固定主题上限（每个范围 \g<1> 个）",
    }),
    (re.compile(r"(?s)^Guest name exceeds (.+) characters$"), {
        "fr": r"Le nom d'invité dépasse \g<1> caractères",
        "es": r"El nombre de invitado supera los \g<1> caracteres",
    }),
    (re.compile(r"(?s)^Impossible de lire la vidéo : (.+)$"), {
        "en": r"Could not read the video: \g<1>",
        "es": r"No se pudo leer el vídeo: \g<1>",
    }),
    (re.compile(r"(?s)^Impossible de récupérer l'audio \(HTTP (.+)\)$"), {
        "en": r"Could not fetch the audio (HTTP \g<1>)",
        "es": r"No se pudo recuperar el audio (HTTP \g<1>)",
    }),
    (re.compile(r"(?s)^Impossible de récupérer la page : (.+)$"), {
        "en": r"Could not fetch the page: \g<1>",
        "es": r"No se pudo recuperar la página: \g<1>",
    }),
    (re.compile(r"(?s)^Impossible de récupérer le PDF : (.+)$"), {
        "en": r"Could not fetch the PDF: \g<1>",
        "es": r"No se pudo recuperar el PDF: \g<1>",
    }),
    (re.compile(r"(?s)^Impossible de récupérer le post Reddit : (.+)$"), {
        "en": r"Could not fetch the Reddit post: \g<1>",
        "es": r"No se pudo recuperar la publicación de Reddit: \g<1>",
    }),
    (re.compile(r"(?s)^Limite de (.+) webhooks atteinte : supprimez-en un d'abord\.$"), {
        "en": r"Limit of \g<1> webhooks reached: delete one first.",
        "es": r"Límite de \g<1> webhooks alcanzado: elimina uno primero.",
    }),
    (re.compile(r"(?s)^Limite de (.+) sources atteinte : supprimez-en une d'abord\.$"), {
        "en": r"Limit of \g<1> sources reached: delete one first.",
        "es": r"Límite de \g<1> fuentes alcanzado: elimina una primero.",
    }),
    (re.compile(r"(?s)^Limite de (.+) vues atteinte : supprimez-en une d'abord\.$"), {
        "en": r"Limit of \g<1> views reached: delete one first.",
        "es": r"Límite de \g<1> vistas alcanzado: elimina una primero.",
    }),
    (re.compile(r"(?s)^Clé\(s\) de filtre non reconnue\(s\) : (.+)\.$"), {
        "en": r"Unrecognised filter key(s): \g<1>.",
        "es": r"Clave(s) de filtro no reconocida(s): \g<1>.",
    }),
    (re.compile(r"(?s)^tags doit être une liste d'au plus (.+) entrées\.$"), {
        "en": r"tags must be a list of at most \g<1> entries.",
        "es": r"tags debe ser una lista de como máximo \g<1> entradas.",
    }),
    (re.compile(r"(?s)^name doit être non vide \(max (.+) caractères\)\.$"), {
        "en": r"name must be non-empty (max \g<1> characters).",
        "es": r"name debe ser no vacío (máx. \g<1> caracteres).",
    }),
    (re.compile(r"(?s)^(.+) dépasse (.+) caractères\.$"), {
        "en": r"\g<1> exceeds \g<2> characters.",
        "es": r"\g<1> supera los \g<2> caracteres.",
    }),
    (re.compile(
        r"(?s)^url doit être une URL http\(s\) non vide \(max (.+) caractères\)\.$"
    ), {
        "en": r"url must be a non-empty http(s) URL (max \g<1> characters).",
        "es": r"url debe ser una URL http(s) no vacía (máx. \g<1> caracteres).",
    }),
    (re.compile(
        r"(?s)^Vérification manuelle trop récente, réessayez dans (.+) s\.$"
    ), {
        "en": r"Manual check too recent, try again in \g<1> s.",
        "es": r"Comprobación manual demasiado reciente, vuelve a intentarlo en \g<1> s.",
    }),
    (re.compile(r"(?s)^Ollama indisponible: (.+)$"), {
        "en": r"Ollama unavailable: \g<1>",
        "es": r"Ollama no disponible: \g<1>",
    }),
    (re.compile(r"(?s)^PDF illisible : (.+)$"), {
        "en": r"Unreadable PDF: \g<1>",
        "es": r"PDF ilegible: \g<1>",
    }),
    (re.compile(r"(?s)^Requires workspace role: (.+)$"), {
        "fr": r"Rôle d'espace requis : \g<1>",
        "es": r"Rol de espacio requerido: \g<1>",
    }),
    (re.compile(r"(?s)^Too many mentions \(max (.+)\)$"), {
        "fr": r"Trop de mentions (max \g<1>)",
        "es": r"Demasiadas menciones (máx. \g<1>)",
    }),
    (re.compile(r"(?s)^Transcription échouée : (.+)$"), {
        "en": r"Transcription failed: \g<1>",
        "es": r"La transcripción falló: \g<1>",
    }),
    (re.compile(r"(?s)^Unknown notification types: (.+)$"), {
        "fr": r"Types de notification inconnus : \g<1>",
        "es": r"Tipos de notificación desconocidos: \g<1>",
    }),
    (re.compile(r"(?s)^slug must be one of (.+)$"), {
        "fr": r"slug doit être l'un de \g<1>",
        "es": r"slug debe ser uno de \g<1>",
    }),
    # Tag control (#491)
    (re.compile(r"(?s)^(.+) must be a non-empty string of at most (.+) characters$"), {
        "fr": r"\g<1> doit être une chaîne non vide d'au plus \g<2> caractères",
        "es": r"\g<1> debe ser una cadena no vacía de como máximo \g<2> caracteres",
    }),
    (re.compile(r"(?s)^'(.+)' is reserved and cannot be used as (.+)$"), {
        "fr": r"'\g<1>' est réservé et ne peut pas être utilisé comme \g<2>",
        "es": r"'\g<1>' está reservado y no se puede usar como \g<2>",
    }),
    (re.compile(r"(?s)^At most (.+) favorite tags are kept; unpin one first$"), {
        "fr": r"\g<1> tags favoris au plus sont conservés ; désépingle-en un d'abord",
        "es": r"Como máximo \g<1> etiquetas favoritas se conservan; primero quita una",
    }),
    (re.compile(r"(?s)^At most (.+) rules are kept per user$"), {
        "fr": r"\g<1> règles au plus sont conservées par utilisateur",
        "es": r"Como máximo \g<1> reglas se conservan por usuario",
    }),
    (re.compile(r"(?s)^match_type must be one of (.+)$"), {
        "fr": r"match_type doit être l'un de \g<1>",
        "es": r"match_type debe ser uno de \g<1>",
    }),
    (re.compile(r"(?s)^Encodage de réponse non géré : (.+)$"), {
        "en": r"Unsupported response encoding: \g<1>",
        "es": r"Codificación de respuesta no admitida: \g<1>",
    }),
    (re.compile(r"(?s)^sync block content exceeds (.+) characters$"), {
        "fr": r"Le contenu du bloc synchronisé dépasse \g<1> caractères",
        "es": r"El contenido del bloque sincronizado supera los \g<1> caracteres",
    }),
    (re.compile(r"(?s)^at most (.+) sync blocks per resolve$"), {
        "fr": r"\g<1> blocs synchronisés au plus par résolution",
        "es": r"Máximo \g<1> bloques sincronizados por resolución",
    }),
    (re.compile(r"(?s)^operations must contain between 1 and (.+) items$"), {
        "fr": r"operations doit contenir entre 1 et \g<1> éléments",
        "es": r"operations debe contener entre 1 y \g<1> elementos",
    }),
    (re.compile(r"(?s)^Combined content/data of this batch exceeds (.+) bytes$"), {
        "fr": r"Le contenu/les données combinés de ce lot dépassent \g<1> octets",
        "es": r"El contenido o los datos combinados de este lote superan \g<1> bytes",
    }),
    (re.compile(r"(?s)^Expected literal or regex, 1\.\.(.+) characters, got (.+)$"), {
        "fr": r"Texte littéral ou regex attendu, 1 à \g<1> caractères, reçu \g<2>",
        "es": r"Se esperaba literal o regex, de 1 a \g<1> caracteres, recibido \g<2>",
    }),
    (re.compile(r"(?s)^At least (.+) pads, maximum (.+)$"), {
        "fr": r"Au moins \g<1> pads, maximum \g<2>",
        "es": r"Al menos \g<1> pads, máximo \g<2>",
    }),
    (re.compile(r"(?s)^At least (.+) bytes, maximum (.+)$"), {
        "fr": r"Au moins \g<1> octets, maximum \g<2>",
        "es": r"Al menos \g<1> bytes, máximo \g<2>",
    }),
    (re.compile(r"(?s)^Missing required variable\(s\): (.+)$"), {
        "fr": r"Variable(s) requise(s) manquante(s) : \g<1>",
        "es": r"Falta(n) variable(s) requerida(s): \g<1>",
    }),
    # Structured imports: DOCX / PDF / Confluence (#468)
    (re.compile(r"(?s)^PDF trop long \((.+) pages, maximum 300\)$"), {
        "en": r"PDF too long (\g<1> pages, maximum 300)",
        "es": r"PDF demasiado largo (\g<1> páginas, máximo 300)",
    }),
    (re.compile(r"(?s)^Page convertie trop volumineuse pour un pad : (.+) \(1,9 M caractères maximum\)$"), {
        "en": r"Converted page too large for a pad: \g<1> (1.9M characters maximum)",
        "es": r"Página convertida demasiado grande para un pad: \g<1> (máximo 1,9 M de caracteres)",
    }),
    (re.compile(r"(?s)^Archive Confluence trop grande \((.+) pages, maximum 300\)$"), {
        "en": r"Archive too large (\g<1> pages, maximum 300)",
        "es": r"Archivo demasiado grande (\g<1> páginas, máximo 300)",
    }),
    (re.compile(r"(?s)^Page HTML trop volumineuse : (.+) \(maximum 5 Mio\)$"), {
        "en": r"HTML page too large: \g<1> (maximum 5 MiB)",
        "es": r"Página HTML demasiado grande: \g<1> (máximo 5 MiB)",
    }),
    (re.compile(r"(?s)^(.+) trop complexe \((.+) entrées, maximum (.+)\)$"), {
        "en": r"\g<1> too complex (\g<2> entries, maximum \g<3>)",
        "es": r"\g<1> demasiado compleja (\g<2> entradas, máximo \g<3>)",
    }),
    (re.compile(r"(?s)^(.+) trop volumineuse décompressée \(maximum (.+) Mio\)$"), {
        "en": r"\g<1> too large decompressed (maximum \g<2> MiB)",
        "es": r"\g<1> demasiado grande descomprimida (máximo \g<2> MiB)",
    }),
    (re.compile(r"(?s)^(.+) suspecte \(ratio de compression anormal\)$"), {
        "en": r"\g<1> suspicious (abnormal compression ratio)",
        "es": r"\g<1> sospechosa (ratio de compresión anómalo)",
    }),
    (re.compile(r"(?s)^(.+) invalide \(chemin suspect\)$"), {
        "en": r"\g<1> invalid (suspicious path)",
        "es": r"\g<1> no válida (ruta sospechosa)",
    }),
    (re.compile(r"(?s)^(.+) trop profonde \(maximum (.+) niveaux\)$"), {
        "en": r"\g<1> too deep (maximum \g<2> levels)",
        "es": r"\g<1> demasiado profunda (máximo \g<2> niveles)",
    }),
]


def translate_error_detail(detail: object, locale: object) -> object:
    """Translate one error ``detail`` value towards ``locale``.

    Only plain strings in fr/en/es are translated; anything else
    (dict/list details, de/zh-CN, unknown wording) is returned
    unchanged — same object, so callers can identity-check.
    """
    if not isinstance(detail, str) or not detail:
        return detail
    target = normalize_locale(locale, default="")
    if target not in ERROR_LOCALES:
        return detail
    entry = ERROR_MESSAGES.get(detail)
    if entry is not None:
        return entry.get(target, detail)
    for pattern, replacements in ERROR_PATTERNS:
        replacement = replacements.get(target)
        if replacement is not None and pattern.match(detail):
            return pattern.sub(replacement, detail, count=1)
    return detail


def _translated_error_body(body: bytes, locale: str) -> bytes:
    """Return ``body`` with a string ``detail`` translated, or as-is."""
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return body
    if not isinstance(payload, dict):
        return body
    detail = payload.get("detail")
    translated = translate_error_detail(detail, locale)
    if translated is detail or translated == detail:
        return body
    payload = {**payload, "detail": translated}
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class ErrorDetailI18nMiddleware:
    """Translate JSON error ``detail`` strings per ``Accept-Language``.

    Pure ASGI, placed inside the gzip middleware in main.py so it
    always sees the identity body. Requests without a supported
    ``Accept-Language`` (fr/en/es) and non-error responses stream
    through untouched; error JSON bodies are buffered (they are
    small by construction) so the detail can be rewritten and
    ``Content-Length`` / ``Vary`` fixed up.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        request_headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        locale = locale_from_accept_language(
            request_headers.get("accept-language")
        )
        if locale not in ERROR_LOCALES:
            await self.app(scope, receive, send)
            return

        start_message = None
        body_parts: list[bytes] = []

        async def send_wrapper(message):
            nonlocal start_message
            if message["type"] == "http.response.start":
                response_headers = {
                    key.decode("latin-1").lower(): value.decode("latin-1")
                    for key, value in message.get("headers", [])
                }
                if (
                    message.get("status", 200) >= 400
                    and "application/json"
                    in response_headers.get("content-type", "")
                    and "content-encoding" not in response_headers
                ):
                    start_message = message
                    return
                await send(message)
                return
            if message["type"] == "http.response.body" and start_message is not None:
                body_parts.append(message.get("body", b""))
                if message.get("more_body"):
                    return
                body = _translated_error_body(b"".join(body_parts), locale)
                headers = [
                    (key, value)
                    for key, value in start_message.get("headers", [])
                    if key.lower() not in (b"content-length", b"vary")
                ]
                vary = next(
                    (
                        value.decode("latin-1")
                        for key, value in start_message.get("headers", [])
                        if key.lower() == b"vary"
                    ),
                    "",
                )
                vary_parts = [part.strip() for part in vary.split(",") if part.strip()]
                if not any(part.lower() == "accept-language" for part in vary_parts):
                    vary_parts.append("Accept-Language")
                headers.append((b"vary", ", ".join(vary_parts).encode("latin-1")))
                headers.append((b"content-length", str(len(body)).encode("ascii")))
                await send({**start_message, "headers": headers})
                await send({"type": "http.response.body", "body": body})
                start_message = None
                return
            await send(message)

        await self.app(scope, receive, send_wrapper)
