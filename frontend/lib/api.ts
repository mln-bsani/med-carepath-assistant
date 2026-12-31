export type CPAStatus =
  | "success"
  | "not_found"
  | "blocked"
  | "needs_human";

export type CPASource =
  | "firestore"
  | "vector"
  | "safety_guard"
  | "system";

export interface CPAResponse {
  status: CPAStatus;
  source: CPASource;
  answer: string;
  verified: boolean;
  message: string | null;
  needs_human: boolean;
}

const API_BASE_URL =
  process.env.NODE_ENV === "development"
    ? "/backend"
    : (process.env.NEXT_PUBLIC_MCPA_API_URL || "http://127.0.0.1:8000");

export async function askCarePath(
  question: string
): Promise<CPAResponse> {
  const url = API_BASE_URL + "/api/v1/ai/query";

  const response = await fetch(url, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ question }),
  });

  if (!response.ok) {
    const detail = await response.text();
    throw new Error(
      "M-CPA API error (" +
        response.status +
        "): " +
        (detail || response.statusText)
    );
  }

  return (await response.json()) as CPAResponse;
}
