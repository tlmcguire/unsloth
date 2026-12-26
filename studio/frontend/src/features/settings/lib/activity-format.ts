// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

/** Compact "1h 4m" / "3m 20s" / "0.4s" for request and busy time. */
export function formatBusyTime(ms: number): string {
  if (ms < 60_000) return `${Math.round(ms / 100) / 10}s`;
  const seconds = Math.round(ms / 1000);
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

/** A typed value as a whole number inside the server's bounds, or null to discard it. */
export function parseBoundedInt(
  draft: string,
  [low, high]: [number, number],
): number | null {
  const value = Number(draft.trim());
  if (!draft.trim() || !Number.isInteger(value)) return null;
  return Math.min(high, Math.max(low, value));
}
