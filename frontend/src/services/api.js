export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

let onSignedOut = () => {};
export const setSignedOutHandler = (handler) => { onSignedOut = handler; };

async function request(method, path, body) {
  const options = { method, headers: {} };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.body = JSON.stringify(body);
    options.headers["Content-Type"] = "application/json";
  }
  let response;
  try {
    response = await fetch(`/api/v1${path}`, options);
  } catch {
    throw new ApiError("The server cannot be reached. Check that the backend is running.", 0);
  }
  if (response.ok) return response;

  const error = (await response.json().catch(() => null))?.error;
  if (response.status === 401 && !path.startsWith("/auth/")) onSignedOut();
  const details = error?.details
    ?.map((d) => `${d.field.slice(1).join(" ").replaceAll("_", " ")}: ${d.message.replace("Value error, ", "")}`)
    .join("; ");
  throw new ApiError(details || error?.message || "The server is not responding. Try again.", response.status);
}

async function json(...args) {
  const response = await request(...args);
  return response.status === 204 ? null : response.json();
}

export function query(params) {
  const entries = Object.entries(params).filter(([, v]) => v !== "" && v != null);
  return entries.length ? `?${new URLSearchParams(entries)}` : "";
}

export const api = {
  get: (path) => json("GET", path),
  post: (path, body) => json("POST", path, body),
  put: (path, body) => json("PUT", path, body),
  delete: (path) => json("DELETE", path),
  patch: (path, body) => json("PATCH", path, body),
  async download(path, body) {
    const response = await request("POST", path, body);
    const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition"))?.[1] ?? "export";
    const url = URL.createObjectURL(await response.blob());
    const link = Object.assign(document.createElement("a"), { href: url, download: name });
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    return name;
  },
};
