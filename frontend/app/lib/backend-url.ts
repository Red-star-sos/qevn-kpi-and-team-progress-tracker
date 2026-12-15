const LOCAL_BACKEND_ORIGIN = 'http://localhost:8000';

export function backendUrl(path: string): URL {
  const origin = process.env.QEVN_API_URL || LOCAL_BACKEND_ORIGIN;
  return new URL(path.replace(/^\/+/, ''), `${origin.replace(/\/+$/, '')}/`);
}
