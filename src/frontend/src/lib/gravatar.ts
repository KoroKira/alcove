import { useEffect, useState } from "react";

// Gravatar accepts SHA-256 hashes, so WebCrypto replaces crypto-js MD5.
export async function gravatarUrl(email: string, size = 100): Promise<string> {
  const normalized = email.toLowerCase().trim();
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(normalized),
  );
  const hash = [...new Uint8Array(digest)]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
  return `https://www.gravatar.com/avatar/${hash}?s=${size}&d=identicon`;
}

const cache = new Map<string, string>();

export function useGravatarUrl(
  email: string | null | undefined,
  size = 100,
): string | undefined {
  const key = email ? `${email.toLowerCase().trim()}:${size}` : null;
  const [url, setUrl] = useState<string | undefined>(() =>
    key ? cache.get(key) : undefined,
  );

  useEffect(() => {
    if (!email || !key) {
      setUrl(undefined);
      return;
    }
    const cached = cache.get(key);
    if (cached) {
      setUrl(cached);
      return;
    }
    let cancelled = false;
    gravatarUrl(email, size)
      .then((resolved) => {
        cache.set(key, resolved);
        if (!cancelled) setUrl(resolved);
      })
      .catch(() => {
        if (!cancelled) setUrl(undefined);
      });
    return () => {
      cancelled = true;
    };
  }, [email, key, size]);

  return url;
}
