#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! Alcove desktop shell (Tauri 2, issue #65).
//!
//! The shell is a thin launcher: a local page asks for the instance URL,
//! then the main webview navigates to the hosted Alcove instance. All
//! product logic stays server-side.
//!
//! New-window policy (`window.open` / `target="_blank"`), which Tauri
//! denies by default and which made the sign-in button a no-op in the
//! shell (see desktop/FEASIBILITY.md):
//!
//! - Alcove/Auth origins and the instance the user is currently on open
//!   in a dedicated Tauri child window built from the `NewWindowFeatures`
//!   (related webview on Linux, same environment on Windows, same
//!   configuration on macOS), so cookies, `localStorage` and
//!   `window.close()` behave like a browser popup. This covers the
//!   Keycloak account/admin consoles and in-app pad links.
//! - Any other http(s) URL (and `mailto:`/`tel:`) opens in the system
//!   browser via the opener plugin: external links must not navigate
//!   the app webview away from the instance, and must not inherit its
//!   session.
//! - Everything else (`javascript:`, `data:`, `file:`, `magnet:`, ...)
//!   is denied. `about:blank` is the one exception: the PDF export
//!   opens a blank window and writes the document into it.
//!
//! Sign-in itself does not rely on a popup in the shell: AuthDialog
//! detects Tauri and navigates the main window to `/api/auth/login`
//! (full-window redirect through Keycloak and back to `/`), which is
//! the only flow that guarantees the session cookie lands in the app's
//! own cookie jar on every OS. Opening the auth URL in the system
//! browser would authenticate the browser, not the app. The handler
//! above is the safety net for every other popup, including a cached
//! frontend that still opens the login popup.

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

use tauri::webview::{NewWindowResponse, PageLoadEvent};
use tauri::{AppHandle, Manager, Url, WebviewWindowBuilder};

/// Origins that belong to the hosted Alcove deployment. The auth host
/// is included so a login/account popup can follow its Keycloak
/// redirects inside the child window instead of being bounced out.
const ALCOVE_HOSTS: [&str; 3] = [
    "app-alcove.codicam.fr",
    "demo-alcove.codicam.fr",
    "auth-alcove.codicam.fr",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum NewWindowAction {
    /// Dedicated Tauri window sharing the opener's webview profile.
    ChildWindow,
    /// System browser (external content, no app session).
    SystemBrowser,
    /// Refuse the request; `window.open` returns null in the page.
    Deny,
}

/// Pure classification of a new-window request, kept separate from the
/// Tauri plumbing so it is unit-testable without a GUI.
/// `current_hosts` are the hosts the main window and the opener window
/// are currently on: a self-hosted instance entered in the launcher
/// gets child windows for its own origin even though it is not one of
/// the hosted `ALCOVE_HOSTS`.
fn classify_new_window(url: &Url, current_hosts: &[Option<&str>]) -> NewWindowAction {
    match url.scheme() {
        "about" if url.as_str() == "about:blank" => NewWindowAction::ChildWindow,
        "mailto" | "tel" => NewWindowAction::SystemBrowser,
        "http" | "https" => {
            let host = url.host_str().unwrap_or_default();
            if ALCOVE_HOSTS.contains(&host)
                || current_hosts.iter().any(|current| *current == Some(host))
            {
                NewWindowAction::ChildWindow
            } else {
                NewWindowAction::SystemBrowser
            }
        }
        _ => NewWindowAction::Deny,
    }
}

/// The OIDC callback endpoint serves the popup-close page (it sets
/// `auth_completed` in localStorage and calls `window.close()`).
/// WebKitGTK ignores that `window.close()` for a Tauri-created window
/// (measured under Xvfb, issue #65), so the shell closes the child
/// itself once the callback page has loaded. The main window has
/// already received the storage event by then.
fn is_auth_callback(url: &Url) -> bool {
    url.path() == "/api/auth/callback"
}

/// Log line for a new-window decision. Scheme, host and path only:
/// query strings can carry OIDC state nonces and must never be logged.
fn describe(url: &Url) -> String {
    format!(
        "{}://{}{}",
        url.scheme(),
        url.host_str().unwrap_or_default(),
        url.path()
    )
}

fn current_host(handle: &AppHandle, label: &str) -> Option<String> {
    handle
        .get_webview_window(label)
        .and_then(|window| window.url().ok())
        .and_then(|url| url.host_str().map(str::to_owned))
}

/// Build the `on_new_window` handler for the window named `label`.
/// Child windows get the same handler (with their own label) so popups
/// opened from a popup follow the same policy.
fn new_window_handler(
    handle: AppHandle,
    label: String,
    counter: Arc<AtomicUsize>,
) -> impl Fn(Url, tauri::webview::NewWindowFeatures) -> NewWindowResponse<tauri::Wry> + Send + 'static
{
    move |url, features| {
        let main_host = current_host(&handle, "main");
        let opener_host = current_host(&handle, &label);
        let action = classify_new_window(
            &url,
            &[main_host.as_deref(), opener_host.as_deref()],
        );
        eprintln!("[alcove-desktop] new-window {action:?} {}", describe(&url));
        match action {
            NewWindowAction::Deny => NewWindowResponse::Deny,
            NewWindowAction::SystemBrowser => {
                if let Err(error) = tauri_plugin_opener::open_url(url.as_str(), None::<&str>) {
                    eprintln!("[alcove-desktop] system browser failed: {error}");
                }
                // The page gets no window handle for an external link,
                // exactly like a `noopener` browser popup.
                NewWindowResponse::Deny
            }
            NewWindowAction::ChildWindow => {
                let id = counter.fetch_add(1, Ordering::Relaxed);
                let child_label = format!("popup-{id}");
                // Login-sized default for auth popups, app-sized for
                // the rest; `window_features` overrides both when the
                // page asked for an explicit size (width=/height=).
                let (width, height) = if url.path().starts_with("/api/auth/") {
                    (520.0, 720.0)
                } else {
                    (1100.0, 800.0)
                };
                let builder = WebviewWindowBuilder::new(
                    &handle,
                    &child_label,
                    tauri::WebviewUrl::External(url.clone()),
                )
                .title("Alcove")
                .inner_size(width, height)
                .window_features(features)
                .on_document_title_changed(|window, title| {
                    let _ = window.set_title(&title);
                })
                .on_page_load(|window, payload| {
                    if payload.event() == PageLoadEvent::Finished
                        && is_auth_callback(payload.url())
                    {
                        eprintln!(
                            "[alcove-desktop] auth callback loaded, closing popup {}",
                            window.label()
                        );
                        std::thread::spawn(move || {
                            // Let the popup-close script set
                            // localStorage and the storage event reach
                            // the main window before closing.
                            std::thread::sleep(std::time::Duration::from_millis(600));
                            let _ = window.close();
                        });
                    }
                })
                .on_new_window(new_window_handler(
                    handle.clone(),
                    child_label,
                    Arc::clone(&counter),
                ));
                match builder.build() {
                    Ok(window) => NewWindowResponse::Create { window },
                    Err(error) => {
                        eprintln!("[alcove-desktop] child window failed: {error}");
                        NewWindowResponse::Deny
                    }
                }
            }
        }
    }
}

fn main() {
    tauri::Builder::default()
        // Rust-side only: no opener permission is granted in the
        // capabilities, so page JS (local or remote) cannot invoke it.
        .plugin(tauri_plugin_opener::init())
        .setup(|app| {
            // The main window is declared in tauri.conf.json with
            // `create: false` and built here so the new-window handler
            // can be attached; size/title/min-size stay declarative.
            let config = app
                .config()
                .app
                .windows
                .iter()
                .find(|window| window.label == "main")
                .cloned()
                .expect("tauri.conf.json must declare the main window");
            WebviewWindowBuilder::from_config(app, &config)?
                .on_new_window(new_window_handler(
                    app.handle().clone(),
                    "main".to_string(),
                    Arc::new(AtomicUsize::new(0)),
                ))
                .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running Alcove desktop");
}

#[cfg(test)]
mod tests {
    use super::*;

    fn classify(url: &str, current: Option<&str>) -> NewWindowAction {
        classify_new_window(&Url::parse(url).unwrap(), &[current])
    }

    #[test]
    fn login_popup_opens_in_a_child_window() {
        // The exact URL AuthDialog opens on the web.
        assert_eq!(
            classify(
                "https://app-alcove.codicam.fr/api/auth/login?popup=1",
                Some("app-alcove.codicam.fr")
            ),
            NewWindowAction::ChildWindow
        );
    }

    #[test]
    fn keycloak_and_demo_origins_stay_in_the_shell() {
        for url in [
            "https://auth-alcove.codicam.fr/realms/alcove/protocol/openid-connect/auth",
            "https://demo-alcove.codicam.fr/pad/abc",
            "https://app-alcove.codicam.fr/pad/abc",
        ] {
            assert_eq!(classify(url, None), NewWindowAction::ChildWindow, "{url}");
        }
    }

    #[test]
    fn self_hosted_instance_origin_stays_in_the_shell() {
        assert_eq!(
            classify(
                "https://alcove.example.org/api/auth/account",
                Some("alcove.example.org")
            ),
            NewWindowAction::ChildWindow
        );
        // Same path on a different host is not the user's instance.
        assert_eq!(
            classify(
                "https://alcove.example.org/api/auth/account",
                Some("app-alcove.codicam.fr")
            ),
            NewWindowAction::SystemBrowser
        );
    }

    #[test]
    fn external_links_go_to_the_system_browser() {
        for url in [
            "https://discord.gg/example",
            "https://github.com/KoroKira/alcove/blob/main/docs/MCP.md",
            "http://example.com/article",
            "mailto:contact@example.com",
            "tel:+33000000000",
        ] {
            assert_eq!(
                classify(url, Some("app-alcove.codicam.fr")),
                NewWindowAction::SystemBrowser,
                "{url}"
            );
        }
    }

    #[test]
    fn lookalike_hosts_do_not_inherit_the_shell() {
        for url in [
            // Suffix trick: not a codicam.fr subdomain.
            "https://app-alcove.codicam.fr.evil.example/api/auth/login",
            // Userinfo trick: the real host is evil.example.
            "https://app-alcove.codicam.fr@evil.example/api/auth/login",
            "https://evilapp-alcove.codicam.fr.example/",
        ] {
            assert_eq!(
                classify(url, Some("app-alcove.codicam.fr")),
                NewWindowAction::SystemBrowser,
                "{url}"
            );
        }
    }

    #[test]
    fn dangerous_schemes_are_denied() {
        for url in [
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "file:///etc/passwd",
            "magnet:?xt=urn:btih:example",
            "about:config",
        ] {
            assert_eq!(
                classify(url, Some("app-alcove.codicam.fr")),
                NewWindowAction::Deny,
                "{url}"
            );
        }
    }

    #[test]
    fn blank_window_for_pdf_export_is_allowed() {
        assert_eq!(
            classify("about:blank", Some("app-alcove.codicam.fr")),
            NewWindowAction::ChildWindow
        );
    }

    #[test]
    fn auth_callback_page_closes_the_popup() {
        assert!(is_auth_callback(
            &Url::parse("https://app-alcove.codicam.fr/api/auth/callback?code=x&state=y")
                .unwrap()
        ));
        assert!(!is_auth_callback(
            &Url::parse("https://app-alcove.codicam.fr/api/auth/login?popup=1").unwrap()
        ));
        assert!(!is_auth_callback(
            &Url::parse("https://auth-alcove.codicam.fr/realms/alcove/auth").unwrap()
        ));
    }

    #[test]
    fn describe_never_leaks_the_query_string() {
        let url = Url::parse(
            "https://auth-alcove.codicam.fr/realms/alcove/auth?state=secret-nonce&code=secret",
        )
        .unwrap();
        let line = describe(&url);
        assert_eq!(line, "https://auth-alcove.codicam.fr/realms/alcove/auth");
        assert!(!line.contains("secret"));
    }
}
