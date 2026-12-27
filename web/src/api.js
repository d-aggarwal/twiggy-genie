const readError = async (response) => {
  let payload;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  return payload?.error?.next_step || payload?.error?.message || `Request failed (${response.status}).`;
};

export async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    ...options,
    credentials: "include",
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers },
  });
  if (!response.ok) throw new Error(await readError(response));
  return response.status === 204 ? null : response.json();
}

export const signup = (credentials) => api("/auth/signup", { method: "POST", body: JSON.stringify(credentials) });
export const login = (credentials) => api("/auth/login", { method: "POST", body: JSON.stringify(credentials) });
export const logout = () => api("/auth/logout", { method: "POST" });
export const getProfile = () => api("/profile");
export const updateProfile = (profile) => api("/profile", { method: "PUT", body: JSON.stringify(profile) });
