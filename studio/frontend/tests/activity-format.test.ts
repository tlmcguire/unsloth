// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

import assert from "node:assert/strict";
import test from "node:test";
import {
  formatBusyTime,
  parseBoundedInt,
} from "../src/features/settings/lib/activity-format.ts";
import { settingsTabVisible } from "../src/features/settings/settings-tab-visibility.ts";

test("formats busy time at each scale", () => {
  assert.equal(formatBusyTime(400), "0.4s");
  assert.equal(formatBusyTime(200_000), "3m 20s");
  assert.equal(formatBusyTime(3_840_000), "1h 4m");
});

test("clamps typed settings to the server's bounds and discards junk", () => {
  assert.equal(parseBoundedInt("500", [1, 365]), 365);
  assert.equal(parseBoundedInt("0", [1, 365]), 1);
  assert.equal(parseBoundedInt("", [1, 365]), null);
  assert.equal(parseBoundedInt("2.5", [1, 365]), null);
});

test("the activity tab is for the owner only", () => {
  assert.equal(settingsTabVisible("activity", true), true);
  assert.equal(settingsTabVisible("activity", false), false);
});
