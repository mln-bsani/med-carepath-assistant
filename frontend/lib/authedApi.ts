import "@/lib/firebase";
import { getApp } from "firebase/app";
import { getAuth } from "firebase/auth";
import { bearerRequest } from "@/lib/bearer";

export const API_BASE_URL =
  process.env.NODE_ENV === "development"
    ? "/backend"
    : (process.env.NEXT_PUBLIC_MCPA_API_URL || "http://127.0.0.1:8000");

export function mcpaAuth() {
  return getAuth(getApp());
}

export function api<T>(path: string, init?: { method?: "GET" | "POST"; body?: unknown }) {
  return bearerRequest<T>(
    API_BASE_URL,
    path,
    async () => (await mcpaAuth().currentUser?.getIdToken()) ?? null,
    init
  );
}
