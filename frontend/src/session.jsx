import { createContext, useCallback, useContext, useEffect, useState } from 'react';

const SessionContext = createContext(null);
let connection;

async function connect() {
  const response = await fetch('/api/config', { cache: 'no-store' });
  if (!response.ok) throw new Error('The practice service is temporarily unavailable.');
  const config = await response.json();
  if (!config.supabase_url || !config.supabase_public_key) {
    throw new Error('Sign-in is waiting for service configuration.');
  }
  const { createClient } = await import('@supabase/supabase-js');
  return { config, client: createClient(config.supabase_url, config.supabase_public_key, {
    auth: { flowType: 'pkce' },
  }) };
}

export async function fetchJSON(path, options = {}) {
  let response;
  try {
    response = await fetch(path, { cache: 'no-store', ...options });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error('The connection was interrupted. Try again.');
  }
  if (response.status === 204) return null;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(body?.message ?? 'The service is temporarily unavailable.');
    error.code = body?.code;
    error.retryAt = body?.retry_at;
    throw error;
  }
  return body;
}

export function SessionProvider({ children }) {
  const [client, setClient] = useState(null);
  const [config, setConfig] = useState(null);
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const [setupError, setSetupError] = useState(null);
  const [load, setLoad] = useState(0);

  useEffect(() => {
    let active = true;
    let subscription;
    connection ??= connect().catch(error => {
      connection = null;
      throw error;
    });
    connection.then(({ client: authClient, config: settings }) => {
      if (!active) return;
      setClient(authClient);
      setConfig(settings);
      subscription = authClient.auth.onAuthStateChange((_event, next) => {
        if (active) {
          setSession(next);
          setLoading(false);
        }
      }).data.subscription;
    }).catch(error => {
      if (active) {
        setSetupError(error);
        setLoading(false);
      }
    });
    return () => {
      active = false;
      subscription?.unsubscribe();
    };
  }, [load]);

  const token = session?.access_token;
  const api = useCallback((path, options = {}) => {
    const headers = new Headers(options.headers);
    if (token) headers.set('Authorization', 'Bearer ' + token);
    if (typeof options.body === 'string') headers.set('Content-Type', 'application/json');
    return fetchJSON(path, { ...options, headers });
  }, [token]);

  function reconnect() {
    setLoading(true);
    setSetupError(null);
    setLoad(current => current + 1);
  }

  return (
    <SessionContext.Provider value={{ client, session, loading, setupError, reconnect, config, api }}>
      {children}
    </SessionContext.Provider>
  );
}

export function useSession() {
  return useContext(SessionContext);
}

export function useRemote(path) {
  const { api } = useSession();
  const [state, setState] = useState({ data: null, error: null, loading: Boolean(path) });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    setState({ data: null, error: null, loading: true });
    api(path, { signal: controller.signal })
      .then(data => {
        if (!controller.signal.aborted) setState({ data, error: null, loading: false });
      })
      .catch(error => {
        if (!controller.signal.aborted) setState({ data: null, error, loading: false });
      });
    return () => controller.abort();
  }, [api, path, version]);
  return { ...state, reload: () => setVersion(current => current + 1) };
}
