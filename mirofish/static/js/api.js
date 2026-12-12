// Pequeno cliente da API local.

export class ApiError extends Error {}

export async function api(method, path, body, isForm = false) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) {
      opts.body = body;
    } else {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
  }
  let res;
  try {
    res = await fetch('/api' + path, opts);
  } catch (e) {
    throw new ApiError('Sem ligação ao servidor local. A aplicação ainda está aberta?');
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* resposta vazia */ }
  if (!res.ok || !data || data.ok === false) {
    throw new ApiError((data && data.error) || `Erro ${res.status}`);
  }
  return data.data;
}

export const get = (p) => api('GET', p);
export const post = (p, b = {}) => api('POST', p, b);
export const put = (p, b = {}) => api('PUT', p, b);
export const del = (p) => api('DELETE', p);

/** Acompanha uma tarefa até terminar. Devolve {promise, stop}. */
export function pollJob(jobId, onUpdate, interval = 900) {
  let stopped = false;
  let timer = null;
  const promise = new Promise((resolve, reject) => {
    const tick = async () => {
      if (stopped) return;
      try {
        const job = await get('/jobs/' + jobId);
        onUpdate && onUpdate(job);
        if (['done', 'error', 'cancelled', 'interrupted'].includes(job.status)) {
          resolve(job);
          return;
        }
      } catch (e) {
        if (stopped) return;
      }
      timer = setTimeout(tick, interval);
    };
    tick();
  });
  return { promise, stop: () => { stopped = true; clearTimeout(timer); } };
}
