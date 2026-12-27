// No imports, so it can be tested with Node alone.
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function bearerRequest<T>(
  baseUrl: string,
  path: string,
  getToken: () => Promise<string | null>,
  init: { method?: "GET" | "POST"; body?: unknown } = {},
  fetchImpl: typeof fetch = fetch
): Promise<T> {
  const token = await getToken();
  if (!token) throw new ApiError(401, "Sign in required.");
  const headers: Record<string, string> = { Authorization: "Bearer " + token };
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetchImpl(baseUrl + path, {
    method: init.method ?? "GET",
    headers,
    cache: "no-store",
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = typeof data?.detail === "string" ? data.detail : "Request failed.";
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}
