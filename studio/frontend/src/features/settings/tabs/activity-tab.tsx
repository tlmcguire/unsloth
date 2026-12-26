// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Spinner } from "@/components/ui/spinner";
import { Switch } from "@/components/ui/switch";
import { useIsAccountOwner } from "@/features/auth";
import { type TranslationKey, useT } from "@/i18n";
import { toast } from "@/lib/toast";
import { useCallback, useEffect, useState } from "react";
import {
  type ActivityLevel,
  type ActivityPolicy,
  type ActivitySettings,
  fetchActivitySettings,
  updateActivityPolicy,
} from "../api/activity";
import { ActivityRecords } from "../components/activity-records";
import { SettingsRow } from "../components/settings-row";
import { SettingsSection } from "../components/settings-section";
import { parseBoundedInt } from "../lib/activity-format";

type Toggle = {
  [K in keyof ActivityPolicy]: ActivityPolicy[K] extends boolean ? K : never;
}[keyof ActivityPolicy];
type Amount = Exclude<keyof ActivityPolicy, Toggle | "level">;

const RECORDED: [Toggle, TranslationKey][] = [
  ["record_api_requests", "settings.activity.apiRequests"],
  ["record_ui_requests", "settings.activity.uiRequests"],
  ["record_model_events", "settings.activity.modelEvents"],
  ["record_sessions", "settings.activity.sessions"],
  ["record_error_messages", "settings.activity.errorMessages"],
  ["show_resource_usage", "settings.activity.resourceUsage"],
];
const CONTENT: [Toggle, TranslationKey][] = [
  ["capture_prompts", "settings.activity.capturePrompts"],
  ["capture_responses", "settings.activity.captureResponses"],
  ["content_only_on_errors", "settings.activity.failedOnly"],
];
const RETENTION: [Amount, TranslationKey][] = [
  ["metadata_retention_days", "settings.activity.metadataDays"],
  ["content_retention_days", "settings.activity.contentDays"],
  ["max_records", "settings.activity.maxRecords"],
  ["active_window_minutes", "settings.activity.activeMinutes"],
];

function NumberRow({
  label,
  value,
  bounds,
  disabled,
  onSave,
}: {
  label: string;
  value: number;
  bounds: [number, number];
  disabled: boolean;
  onSave: (value: number) => void;
}) {
  // Null while untouched, so a saved change from elsewhere shows through.
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    const next = draft === null ? null : parseBoundedInt(draft, bounds);
    setDraft(null);
    if (next !== null && next !== value) onSave(next);
  };
  return (
    <SettingsRow label={label} description={`${bounds[0]}–${bounds[1]}`}>
      <Input
        type="number"
        className="w-28"
        aria-label={label}
        min={bounds[0]}
        max={bounds[1]}
        disabled={disabled}
        value={draft ?? String(value)}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") commit();
        }}
      />
    </SettingsRow>
  );
}

export function ActivityTab() {
  const owner = useIsAccountOwner();
  return owner ? <OwnerActivityTab /> : null;
}

function OwnerActivityTab() {
  const t = useT();
  const [settings, setSettings] = useState<ActivitySettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [confirm, setConfirm] = useState<"content" | null>(null);

  const fail = useCallback(
    (reason: unknown) =>
      setError(
        reason instanceof Error
          ? reason.message
          : t("settings.activity.failed"),
      ),
    [t],
  );

  useEffect(() => {
    let canceled = false;
    fetchActivitySettings()
      .then((result) => !canceled && setSettings(result))
      .catch((reason: unknown) => !canceled && fail(reason));
    return () => {
      canceled = true;
    };
  }, [fail]);

  async function perform(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      setRevision((n) => n + 1);
    } catch (reason) {
      // A toast, because the control that failed may be far below the top of the tab.
      toast.error(
        reason instanceof Error
          ? reason.message
          : t("settings.activity.failed"),
      );
    } finally {
      setBusy(false);
    }
  }

  const save = (changes: Partial<ActivityPolicy>) =>
    void perform(async () => setSettings(await updateActivityPolicy(changes)));

  if (!settings) {
    return error ? (
      <p className="text-destructive text-sm">{error}</p>
    ) : (
      <Spinner />
    );
  }
  const { policy, limits } = settings;

  const toggle = ([field, label]: [Toggle, TranslationKey]) => (
    <SettingsRow key={field} label={t(label)}>
      <Switch
        aria-label={t(label)}
        checked={policy[field]}
        disabled={busy}
        onCheckedChange={(checked) => save({ [field]: checked })}
      />
    </SettingsRow>
  );
  const amount = ([field, label]: [Amount, TranslationKey]) => (
    <NumberRow
      key={field}
      label={t(label)}
      value={policy[field]}
      bounds={limits[field]}
      disabled={busy}
      onSave={(value) => save({ [field]: value })}
    />
  );

  return (
    <div className="flex flex-col gap-6">
      <SettingsSection
        title={t("settings.activity.title")}
        description={t("settings.activity.description")}
      >
        {settings.monitor_enabled ? null : (
          <p className="py-2 text-destructive text-sm">
            {t("settings.activity.monitorDisabled")}
          </p>
        )}
        {error ? (
          <p className="py-2 text-destructive text-sm">{error}</p>
        ) : null}
        <SettingsRow label={t("settings.activity.level")}>
          <Select
            value={policy.level}
            disabled={busy}
            onValueChange={(value) => {
              // Reading other people's content is confirmed first.
              if (value === "content") setConfirm("content");
              else save({ level: value as ActivityLevel });
            }}
          >
            <SelectTrigger size="sm" aria-label={t("settings.activity.level")}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent align="end">
              <SelectItem value="off">
                {t("settings.activity.levelOff")}
              </SelectItem>
              <SelectItem value="metadata">
                {t("settings.activity.levelMetadata")}
              </SelectItem>
              <SelectItem value="content">
                {t("settings.activity.levelContent")}
              </SelectItem>
            </SelectContent>
          </Select>
        </SettingsRow>
        {policy.level === "off" ? null : RECORDED.map(toggle)}
      </SettingsSection>
      {policy.level === "content" ? (
        <SettingsSection title={t("settings.activity.contentTitle")}>
          {CONTENT.map(toggle)}
          {amount(["max_content_chars", "settings.activity.maxChars"])}
        </SettingsSection>
      ) : null}
      <SettingsSection title={t("settings.activity.retentionTitle")}>
        {RETENTION.map(amount)}
      </SettingsSection>
      <ActivityRecords revision={revision} />
      <AlertDialog
        open={confirm === "content"}
        onOpenChange={(open) => !open && setConfirm(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("settings.activity.levelContent")}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t("settings.activity.contentWarning")}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                save({ level: "content" });
                setConfirm(null);
              }}
            >
              {t("settings.activity.turnOn")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
