/**
 * Mermaid colours for the document preview, matte violet Alcove
 * (#534AB7 arch, #AFA9EC pale), light or dark like the rest of the UI.
 * Text on node fills is above 7:1 in both modes (see mermaidTheme.test).
 */
export const ALCOVE_VIOLET = '#534AB7';

export function mermaidThemeVariables(dark: boolean): Record<string, string | boolean> {
  return dark
    ? {
      darkMode: true,
      background: '#1E1E2E',
      primaryColor: '#2A2650',
      primaryTextColor: '#ECEBFA',
      primaryBorderColor: ALCOVE_VIOLET,
      secondaryColor: '#232036',
      secondaryTextColor: '#ECEBFA',
      tertiaryColor: '#1E1B33',
      tertiaryTextColor: '#ECEBFA',
      lineColor: '#AFA9EC',
      textColor: '#ECEBFA',
      edgeLabelBackground: '#232036',
    }
    : {
      darkMode: false,
      background: '#FFFFFF',
      primaryColor: '#EEEDFA',
      primaryTextColor: '#1F1B4D',
      primaryBorderColor: ALCOVE_VIOLET,
      secondaryColor: '#F5F4FC',
      secondaryTextColor: '#1F1B4D',
      tertiaryColor: '#FFFFFF',
      tertiaryTextColor: '#1F1B4D',
      lineColor: ALCOVE_VIOLET,
      textColor: '#1F1B4D',
      edgeLabelBackground: '#FFFFFF',
    };
}
