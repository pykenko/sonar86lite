// Talking to the Python server.

export async function get(path) {
  return read(await request(`/api/${path}`));
}

export async function post(path, body = {}, options = {}) {
  return read(await request(`/api/${path}`, {
    method: "POST",
    headers: { "X-Sonar86": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
    ...options,
  }));
}

export async function upload(file) {
  return read(await request(`/api/upload?name=${encodeURIComponent(file.name)}`, {
    method: "POST", headers: { "X-Sonar86": "1" }, body: file,
  }));
}

async function request(url, options) {
  try {
    return await fetch(url, options);
  } catch {
    throw new Error("Sonar86 Lite isn't running. Start it again in the terminal.");
  }
}

async function read(response) {
  const value = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(value.error || "Something went wrong.");
  return value;
}

export const audioURL = (track) => `/audio/${encodeURIComponent(track.file)}?v=${track.version}`;
export const artURL = (track, size) => `/art/${encodeURIComponent(track.file)}?size=${size}&v=${track.version}`;
