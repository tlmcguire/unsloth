// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

/** What the backend's /api/activity/disclosure says the owner can see (#26691). */
export interface ActivityDisclosure {
  enabled: boolean;
  level: "off" | "metadata" | "content";
  api_requests?: boolean;
  ui_requests?: boolean;
  model_events?: boolean;
  sessions?: boolean;
  error_messages?: boolean;
  prompts?: boolean;
  responses?: boolean;
  content_only_on_errors?: boolean;
  metadata_retention_days?: number;
  content_retention_days?: number | null;
}

export type NoticeItem =
  | "apiRequests"
  | "uiRequests"
  | "modelEvents"
  | "sessions"
  | "errorMessages"
  | "prompts"
  | "responses";

export interface Notice {
  items: NoticeItem[];
  contentOnlyOnErrors: boolean;
  metadataDays: number | null;
  contentDays: number | null;
}

/** Null when there is nothing to tell the user. */
export function describeDisclosure(
  disclosure: ActivityDisclosure | null,
): Notice | null {
  if (!disclosure?.enabled) return null;
  const requests = Boolean(disclosure.api_requests || disclosure.ui_requests);
  // Content and errors come from requests, so they are only claimed when requests are recorded.
  const prompts = requests && Boolean(disclosure.prompts);
  const responses = requests && Boolean(disclosure.responses);
  const items: [NoticeItem, boolean | undefined][] = [
    ["apiRequests", disclosure.api_requests],
    ["uiRequests", disclosure.ui_requests],
    ["modelEvents", disclosure.model_events],
    ["sessions", disclosure.sessions],
    ["errorMessages", requests && disclosure.error_messages],
    ["prompts", prompts],
    ["responses", responses],
  ];
  const shown = items.filter(([, on]) => on).map(([item]) => item);
  if (shown.length === 0) return null;
  const content = prompts || responses;
  return {
    items: shown,
    contentOnlyOnErrors: content && Boolean(disclosure.content_only_on_errors),
    metadataDays: disclosure.metadata_retention_days ?? null,
    contentDays: content ? (disclosure.content_retention_days ?? null) : null,
  };
}
