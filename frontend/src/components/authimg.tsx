import {useEffect, useState} from 'react';
import {api, apiBase} from '../lib/api';

// Authenticated image previews: /api/... image endpoints need the Bearer
// token, which a plain <img> cannot send. Fetch as a blob through the API
// client (which attaches auth + refresh) and show an object URL instead.
const cache = new Map<string, Promise<string>>();

export function needsAuth(url?: string | null): boolean {
  if (!url) return false;
  return url.startsWith('/api/') || url.startsWith(apiBase() + '/');
}

export function fetchAuthImageUrl(
  url: string,
  fetcher: (path: string) => Promise<any> = (p) => api(p),
): Promise<string> {
  if (!needsAuth(url)) return Promise.resolve(url);
  const key = (localStorage.getItem('app_server_url') || '') + '|' + (localStorage.getItem('app_token') || '') + '|' + url;
  if (!cache.has(key)) {
    const path = url.startsWith('/api/') ? url.slice(4) : url.slice(apiBase().length);
    // Promise.resolve().then(...) so a fetcher that throws synchronously
    // (or returns a non-promise) rejects the cached promise instead of
    // throwing inside the effect and crashing the render tree.
    cache.set(key, Promise.resolve().then(() => fetcher(path)).then((b: any) =>
      b instanceof Blob ? URL.createObjectURL(b)
        : Promise.reject(new Error('not an image'))));
  }
  return cache.get(key)!.catch((e) => { cache.delete(key); throw e; });
}

export function useAuthImageUrl(url?: string | null): string {
  const [src, setSrc] = useState('');
  useEffect(() => {
    let alive = true;
    setSrc('');
    if (!url) return;
    fetchAuthImageUrl(url)
      .then((u) => { if (alive) setSrc(u); })
      .catch(() => { if (alive) setSrc(''); });
    return () => { alive = false; };
  }, [url]);
  return src;
}

export function AuthImg({src, alt = '', className, style, fallback}: {
  src?: string | null; alt?: string; className?: string;
  style?: React.CSSProperties; fallback?: React.ReactNode;
}) {
  const resolved = useAuthImageUrl(src);
  const [failed, setFailed] = useState(false);
  useEffect(() => { setFailed(false); }, [src]);
  if (!src || failed || !resolved) {
    return fallback !== undefined ? <>{fallback}</> : (
      <div aria-hidden className={className}
        style={{...style, background: 'rgba(148,163,184,.25)'}} />
    );
  }
  return <img src={resolved} alt={alt} className={className} style={style}
    loading="lazy" onError={() => setFailed(true)} />;
}
