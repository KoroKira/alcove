import { describe, expect, it } from 'vitest';
import { sanitizeMarkdownHtml } from './markdownSanitize';

describe('sanitizeMarkdownHtml', () => {
  it('keeps imported attachment data URIs (image src, PDF/audio/video href)', () => {
    const html = sanitizeMarkdownHtml(
      '<p><img src="data:image/png;base64,iVBORw==" alt="a">'
      + '<a href="data:application/pdf;base64,JVBERi0=">rapport</a>'
      + '<a href="data:audio/mpeg;base64,SUQz">audio</a>'
      + '<a href="https://example.com">site</a></p>',
    );
    expect(html).toContain('src="data:image/png;base64,iVBORw=="');
    expect(html).toContain('href="data:application/pdf;base64,JVBERi0="');
    expect(html).toContain('href="data:audio/mpeg;base64,SUQz"');
    expect(html).toContain('href="https://example.com"');
  });

  it('still strips script-bearing URIs', () => {
    const html = sanitizeMarkdownHtml(
      '<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>'
      + '<a href="data:image/svg+xml;base64,PHN2Zz4=">y</a>'
      + '<a href="javascript:alert(1)">z</a>'
      + '<img src="x" onerror="alert(1)">',
    );
    expect(html).not.toContain('data:text/html');
    expect(html).not.toContain('data:image/svg+xml');
    expect(html).not.toContain('javascript:');
    expect(html).not.toContain('onerror');
  });
});
