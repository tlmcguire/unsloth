// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

import assert from "node:assert/strict";
import test from "node:test";
import { describeDisclosure } from "../src/features/activity-notice/disclosure.ts";

const content = {
  enabled: true,
  level: "content",
  api_requests: true,
  ui_requests: false,
  model_events: true,
  sessions: false,
  error_messages: false,
  prompts: true,
  responses: false,
  content_only_on_errors: false,
  metadata_retention_days: 30,
  content_retention_days: 7,
} as const;

test("says nothing while recording is off or unknown", () => {
  assert.equal(describeDisclosure(null), null);
  assert.equal(describeDisclosure({ enabled: false, level: "off" }), null);
});

test("lists only what is recorded, with both retention periods", () => {
  assert.deepEqual(describeDisclosure(content), {
    items: ["apiRequests", "modelEvents", "prompts"],
    contentOnlyOnErrors: false,
    metadataDays: 30,
    contentDays: 7,
  });
});

test("claims no content or errors when no requests are recorded", () => {
  const notice = describeDisclosure({
    ...content,
    api_requests: false,
    error_messages: true,
    content_only_on_errors: true,
  });
  assert.deepEqual(notice?.items, ["modelEvents"]);
  assert.equal(notice?.contentOnlyOnErrors, false);
  assert.equal(notice?.contentDays, null);
});

test("says nothing when every kind of recording is switched off", () => {
  assert.equal(
    describeDisclosure({ ...content, api_requests: false, model_events: false }),
    null,
  );
});
