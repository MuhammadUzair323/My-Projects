// Bootstrap: discover the local server's operational config, then fetch a
// one-time WS upgrade token and open the socket. No secrets leave the
// browser — everything is same-origin over loopback.

const API = {
  config: "/api/config",
  token: "/api/ws-token",
};

let cached = null;

/** GET /api/config and cache it. Throws if the API is unreachable. */
export async function fetchConfig() {
  if (cached) {
    return cached;
  }
  const res = await fetch(API.config, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`config endpoint returned ${res.status}`);
  }
  cached = await res.json();
  return cached;
}

/** Mint a fresh one-time upgrade token via the HTTP API. */
export async function fetchToken() {
  const res = await fetch(API.token, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`token endpoint returned ${res.status}`);
  }
  const body = await res.json();
  if (!body.token) {
    throw new Error("token endpoint returned no token");
  }
  return body.token;
}

/** Build the WS URL: ws scheme on the current host, server's ws_port. */
export function wsUrl(config) {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${location.hostname}:${config.ws_port}/`;
}
