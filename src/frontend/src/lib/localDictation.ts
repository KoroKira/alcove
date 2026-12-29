interface LocalRecognizer {
  processLocally: boolean;
  lang: string;
  onresult: (event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onerror: () => void;
  onend: () => void;
  start(): void;
  abort(): void;
}

interface RecognizerClass {
  new(): LocalRecognizer;
  available(options: { langs: string[]; processLocally: true }): Promise<string>;
}

// Never install a language pack, request remote recognition or create a
// property on a legacy recognizer that would silently ignore the flag.
export async function localDictation(lang: string) {
  const browser = window as Window & {
    SpeechRecognition?: RecognizerClass;
    webkitSpeechRecognition?: RecognizerClass;
  };
  const Speech = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
  try {
    if (!Speech || typeof Speech.available !== 'function'
      || !('processLocally' in Speech.prototype)
      || await Speech.available({ langs: [lang], processLocally: true }) !== 'available') return null;
    const mic = new Speech();
    mic.lang = lang;
    mic.processLocally = true;
    return mic.processLocally === true ? mic : null;
  } catch {
    return null;
  }
}
