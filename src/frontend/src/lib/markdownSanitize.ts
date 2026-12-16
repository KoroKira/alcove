import DOMPurify, { type Config } from 'dompurify';

/**
 * DOMPurify config for rendered Markdown.
 *
 * Imported attachments (Obsidian/Notion import) and pasted images live
 * inline as `data:` URIs. DOMPurify's default URI policy only allows
 * `data:` on `<img src>`, which would strip the href of an imported
 * PDF/audio/video link. This regexp mirrors DOMPurify's default and adds
 * exactly the attachment MIME types the importer can embed, base64 only.
 * `data:text/html` and `data:image/svg+xml` (script-bearing) stay blocked.
 */
export const MARKDOWN_ALLOWED_URI_REGEXP =
  /^(?:(?:(?:f|ht)tps?|mailto|tel|callto|sms|cid|xmpp|matrix):|data:(?:image\/(?:png|jpeg|gif|webp|avif|bmp)|application\/pdf|audio\/(?:mpeg|wav|ogg)|video\/(?:mp4|webm));base64,|[^a-z]|[a-z+.\-]+(?:[^a-z+.\-:]|$))/i;

export function sanitizeMarkdownHtml(html: string, config: Config = {}): string {
  return DOMPurify.sanitize(html, { ...config, ALLOWED_URI_REGEXP: MARKDOWN_ALLOWED_URI_REGEXP });
}
