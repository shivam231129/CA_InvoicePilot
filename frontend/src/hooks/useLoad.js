import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../services/api.js";

/** Load a path and reload when it changes. Late replies for an old path are ignored. */
export function useLoad(path) {
  const [state, setState] = useState({ data: null, error: "", path: null });
  const latest = useRef(path);
  latest.current = path;

  const reload = useCallback(async () => {
    try {
      const data = await api.get(path);
      if (latest.current === path) setState({ data, error: "", path });
    } catch (error) {
      if (latest.current === path) setState((s) => ({ ...s, error: error.message, path }));
    }
  }, [path]);

  useEffect(() => { reload(); }, [reload]);
  const setData = useCallback((data) => setState({ data, error: "", path: latest.current }), []);
  return { data: state.data, error: state.error, loading: state.path !== path, reload, setData };
}
