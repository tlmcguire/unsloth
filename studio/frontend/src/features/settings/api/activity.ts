// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

import { authFetch } from "@/features/auth";
import { readFastApiError } from "@/lib/format-fastapi-error";

export type ActivityLevel = "off" | "metadata" | "content";

export interface ActivityPolicy {
  level: ActivityLevel;
  record_api_requests: boolean;
  record_ui_requests: boolean;
  record_model_events: boolean;
  record_sessions: boolean;
  record_error_messages: boolean;
  show_resource_usage: boolean;
  capture_prompts: boolean;
  capture_responses: boolean;
  content_only_on_errors: boolean;
  max_content_chars: number;
  metadata_retention_days: number;
  content_retention_days: number;
  max_records: number;
  active_window_minutes: number;
}

export interface ActivitySettings {
  policy: ActivityPolicy;
  limits: Record<string, [number, number]>;
  monitor_enabled: boolean;
}

export interface ActivityUser {
  account_id: string;
  username: string;
  requests: number;
  errors: number;
  total_tokens: number;
  busy_ms: number;
  last_seen_at: number | null;
  active: boolean;
}

/** `username` is null once the account has been deleted. */
export interface ActivityRecord {
  id: string;
  username: string | null;
  account_id: string;
  finished_at: number;
  endpoint: string;
  model: string;
  status: string;
  via_api_key: number;
  total_tokens: number | null;
  duration_ms: number | null;
  error: string | null;
  event: string | null;
  reason: string | null;
  has_content?: number;
  prompt?: string | null;
  reply?: string | null;
  prompt_truncated?: number;
  reply_truncated?: number;
}

export interface ActivitySession {
  account_id: string;
  username: string | null;
  via_api_key: number;
  started_at: number;
  last_seen_at: number;
}

export interface ActivityResources {
  enabled: boolean;
  cpu_percent?: number;
  memory_used_bytes?: number;
  memory_total_bytes?: number;
  gpu?: {
    devices?: {
      gpu_utilization_pct?: number | null;
      vram_used_gb?: number | null;
      vram_total_gb?: number | null;
    }[];
  };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await authFetch(`/api/activity${path}`, init);
  if (!response.ok) {
    throw new Error(
      await readFastApiError(response, "Activity request failed"),
    );
  }
  return (await response.json()) as T;
}

export const fetchActivitySettings = () => request<ActivitySettings>("/policy");

export const updateActivityPolicy = (changes: Partial<ActivityPolicy>) =>
  request<ActivitySettings>("/policy", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(changes),
  });

/** Server-side filters; an unset one matches everything. */
export interface ActivityFilters {
  account_id?: string;
  model?: string;
  status?: string;
  source?: string;
  days?: number;
  before?: number;
}

export interface ActivityModelUsage {
  model: string;
  users: number;
  requests: number;
  errors: number;
  total_tokens: number;
  busy_ms: number;
}

function query(filters: ActivityFilters): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(filters)) {
    if (value !== undefined) params.set(name, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

export const fetchActivityUsers = async (filters: ActivityFilters) =>
  (await request<{ users: ActivityUser[] }>(`/users${query(filters)}`)).users;

export const fetchActivityModelUsage = async (filters: ActivityFilters) =>
  (
    await request<{ models: ActivityModelUsage[] }>(
      `/usage/models${query(filters)}`,
    )
  ).models;

export const fetchActivityRequests = async (filters: ActivityFilters) =>
  (await request<{ requests: ActivityRecord[] }>(`/requests${query(filters)}`))
    .requests;

export const fetchActivityRequest = (id: string) =>
  request<ActivityRecord>(`/requests/${encodeURIComponent(id)}`);

export const fetchActivityModelEvents = async (filters: ActivityFilters) =>
  (await request<{ events: ActivityRecord[] }>(`/models${query(filters)}`))
    .events;

export const fetchActivitySessions = async (filters: ActivityFilters) =>
  (await request<{ sessions: ActivitySession[] }>(`/sessions${query(filters)}`))
    .sessions;

export const fetchActivityResources = () =>
  request<ActivityResources>("/resources");

export const deleteActivityRecords = () =>
  request<{ cleared: boolean }>("/records", { method: "DELETE" });

export interface ActivityLoadedModel {
  id: string;
  /** What /unload matches, which can differ from the advertised id. */
  unload_id: string;
  loaded_by: string | null;
  shared_with: string[];
}

export const fetchActivityLoadedModels = async () =>
  (await request<{ models: ActivityLoadedModel[] }>("/loaded")).models;
