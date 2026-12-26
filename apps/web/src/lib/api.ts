export interface UserPublic {
  id: string;
  email: string;
  display_name: string;
  role: string;
  locale: "id" | "en";
  created_at: string;
}

export interface AuthResponse {
  user: UserPublic;
  csrf_token: string;
}

export interface ConversationItem {
  id: string;
  title: string;
  model_id: string | null;
  created_at: string;
  updated_at: string;
}

const API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/+$/, "");

export function chatApiBaseUrls(base = API_BASE): { standard: string; compact: string } {
  const root = base.replace(/\/+$/, "");
  return { standard: `${root}/v1`, compact: `${root}/v1/compact` };
}

export function readCsrfCookie(cookieString?: string): string {
  const source =
    cookieString ?? (typeof document !== "undefined" ? document.cookie : "");
  for (const part of source.split(";")) {
    const [rawKey, ...rest] = part.trim().split("=");
    if (rawKey === "harness_csrf") {
      return decodeURIComponent(rest.join("="));
    }
  }
  return "";
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit & { csrfToken?: string } = {},
): Promise<T> {
  const { csrfToken, headers, ...rest } = options;
  const method = (rest.method ?? "GET").toUpperCase();
  const nextHeaders = new Headers(headers);
  if (rest.body && !nextHeaders.has("Content-Type")) {
    nextHeaders.set("Content-Type", "application/json");
  }
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const token = csrfToken ?? readCsrfCookie();
    if (token) nextHeaders.set("X-CSRF-Token", token);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...rest,
    headers: nextHeaders,
    credentials: "include",
  });
  if (!res.ok) {
    const data = (await res.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(res.status, data?.detail ?? `Request failed (${res.status})`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}
