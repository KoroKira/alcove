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

describe('sanitizeMermaidSvg', () => {
  it('keeps the diagram (svg, style, foreignObject label) and drops handlers and scripts', async () => {
    const { sanitizeMermaidSvg } = await import('./markdownSanitize');
    const svg = '<svg id="m" style="max-width: 480px" viewBox="0 0 10 10"><style>#m .node rect{fill:#EEEDFA}</style>'
      + '<g class="node"><rect width="5" height="5"></rect><foreignObject width="5" height="5"><div><span class="nodeLabel">Idée</span>'
      + '<img src="x" onerror="window.__xssSvg=1"></div></foreignObject></g><script>window.__xssSvg=2</script>'
      + '<a href="javascript:alert(1)"><text>t</text></a><g onload="window.__xssSvg=3"></g></svg>';
    const host = document.createElement('div');
    host.innerHTML = sanitizeMermaidSvg(svg);
    expect(host.querySelector('svg style')?.textContent).toContain('#EEEDFA');
    expect(host.querySelector('foreignObject .nodeLabel')?.textContent).toBe('Idée');
    expect((host.querySelector('svg') as SVGElement | null)?.style.maxWidth).toBe('480px');
    expect(host.querySelector('script, [onerror], [onload]')).toBeNull();
    expect(host.querySelector('a')?.getAttribute('href') ?? '').not.toMatch(/javascript/i);
    expect((window as unknown as Record<string, unknown>).__xssSvg).toBeUndefined();
  });
});
