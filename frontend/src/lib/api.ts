export class ApiRequestError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields: Record<string, string[]>;

  constructor(status: number, code: string, message: string, fields: Record<string, string[]> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.fields = fields;
  }
}

type RequestOptions = { method?: string; body?: unknown; headers?: Record<string, string> };

export async function api<T = unknown>(path: string, options: RequestOptions = {}): Promise<T> {
  return (await apiWithMeta<T>(path, options)).data;
}

export async function apiWithMeta<T = unknown, M = Record<string, unknown>>(
  path: string,
  options: RequestOptions = {},
): Promise<{ data: T; meta: M }> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method: options.method ?? "GET",
      headers: { ...(options.body !== undefined && { "content-type": "application/json" }), ...options.headers },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch {
    throw new ApiRequestError(0, "network_error", "Can't reach the server. Check your connection and try again.");
  }
  if (response.status === 204) return { data: undefined as T, meta: {} as M };

  const json = await response.json().catch(() => null);
  if (!response.ok) {
    const error = json?.error;
    throw new ApiRequestError(
      response.status,
      error?.code ?? "http_error",
      error?.message ?? (response.status >= 500 ? "The API is unavailable. Is the backend running?" : `Request failed (${response.status}).`),
      error?.fields,
    );
  }
  return { data: json?.data as T, meta: (json?.meta ?? {}) as M };
}
