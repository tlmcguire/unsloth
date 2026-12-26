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
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { unloadModel } from "@/features/chat";
import { useLocale, useT } from "@/i18n";
import { type ReactNode, useCallback, useEffect, useState } from "react";
import {
  type ActivityFilters,
  type ActivityLoadedModel,
  type ActivityModelUsage,
  type ActivityRecord,
  type ActivityResources,
  type ActivitySession,
  type ActivityUser,
  deleteActivityRecords,
  fetchActivityLoadedModels,
  fetchActivityModelEvents,
  fetchActivityModelUsage,
  fetchActivityRequest,
  fetchActivityRequests,
  fetchActivityResources,
  fetchActivitySessions,
  fetchActivityUsers,
} from "../api/activity";
import { formatBusyTime } from "../lib/activity-format";
import { SettingsSection } from "./settings-section";

const VIEWS = [
  "loaded",
  "users",
  "usage",
  "requests",
  "models",
  "sessions",
] as const;
type View = (typeof VIEWS)[number];
const PERIODS = [1, 7, 30, 90, 365] as const;
const PAGE_SIZE = 100;
const ALL = "__all__";

interface Data {
  loaded: ActivityLoadedModel[];
  users: ActivityUser[];
  usage: ActivityModelUsage[];
  /** Models seen in the period, whatever the other filters say. */
  modelNames: string[];
  requests: ActivityRecord[];
  models: ActivityRecord[];
  sessions: ActivitySession[];
  resources: ActivityResources;
}

function RecordTable({
  headings,
  rows,
  empty,
}: {
  empty?: string;
  headings: string[];
  rows: { key: string; cells: ReactNode[] }[];
}) {
  const t = useT();
  if (rows.length === 0) {
    return (
      <p className="py-3 text-muted-foreground text-sm">
        {empty ?? t("settings.activity.empty")}
      </p>
    );
  }
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            {headings.map((heading) => (
              <TableHead key={heading}>{heading}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.key}>
              {row.cells.map((cell, index) => (
                <TableCell key={headings[index]}>{cell}</TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function FilterSelect({
  label,
  all,
  value,
  options,
  onChange,
}: {
  label: string;
  all: string;
  value: string | undefined;
  options: { value: string; label: string }[];
  onChange: (value: string | undefined) => void;
}) {
  return (
    <Select
      value={value ?? ALL}
      onValueChange={(next) => onChange(next === ALL ? undefined : next)}
    >
      <SelectTrigger size="sm" aria-label={label} className="max-w-56">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>{all}</SelectItem>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/** `revision` changes whenever the settings or records change, to reload. */
export function ActivityRecords({ revision }: { revision: number }) {
  const t = useT();
  const locale = useLocale();
  const [view, setView] = useState<View>("loaded");
  const [filters, setFilters] = useState<ActivityFilters>({ days: 7 });
  const [hasMore, setHasMore] = useState(false);
  const filter = (changes: ActivityFilters) =>
    setFilters((current) => ({ ...current, ...changes }));
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<ActivityRecord | null>(null);
  const [reload, setReload] = useState(0);
  const [confirmClear, setConfirmClear] = useState(false);
  const [unloading, setUnloading] = useState<ActivityLoadedModel | null>(null);

  const fail = useCallback(
    (reason: unknown) =>
      setError(
        reason instanceof Error
          ? reason.message
          : t("settings.activity.failed"),
      ),
    [t],
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: revision and reload are refetch triggers
  useEffect(() => {
    let canceled = false;
    void Promise.all([
      fetchActivityUsers(filters),
      fetchActivityModelUsage(filters),
      fetchActivityModelUsage({ days: filters.days }),
      fetchActivityRequests(filters),
      fetchActivityModelEvents(filters),
      fetchActivitySessions(filters),
      fetchActivityResources(),
      fetchActivityLoadedModels(),
    ])
      .then(
        ([
          users,
          usage,
          seen,
          requests,
          models,
          sessions,
          resources,
          loaded,
        ]) => {
          if (canceled) return;
          setError(null);
          setHasMore(requests.length === PAGE_SIZE);
          setData({
            loaded,
            users,
            usage,
            modelNames: seen.map((row) => row.model).filter(Boolean),
            requests,
            models,
            sessions,
            resources,
          });
        },
      )
      .catch((reason: unknown) => {
        if (!canceled) fail(reason);
      });
    return () => {
      canceled = true;
    };
  }, [filters, revision, reload, fail]);

  function loadOlder() {
    const oldest = data?.requests.at(-1)?.finished_at;
    if (oldest === undefined) return;
    fetchActivityRequests({ ...filters, before: oldest })
      .then((older) => {
        setHasMore(older.length === PAGE_SIZE);
        setData((current) =>
          current
            ? { ...current, requests: [...current.requests, ...older] }
            : current,
        );
      })
      .catch(fail);
  }

  const when = (seconds: number | null) =>
    seconds === null
      ? t("settings.activity.never")
      : new Date(seconds * 1000).toLocaleString(locale);
  const who = (name: string | null) =>
    name ?? t("settings.activity.deletedUser");
  const number = (value: number | null) =>
    value === null ? "" : value.toLocaleString(locale);
  const source = (viaApiKey: number) =>
    viaApiKey
      ? t("settings.activity.sourceApi")
      : t("settings.activity.sourceStudio");

  const resources = data?.resources;
  const gpus = resources?.gpu?.devices ?? [];

  function table() {
    if (!data) return null;
    if (view === "loaded") {
      return (
        <RecordTable
          empty={t("settings.activity.noModels")}
          headings={[
            t("settings.activity.details"),
            t("settings.activity.model"),
            t("settings.activity.loadedBy"),
            t("settings.activity.sharedWith"),
          ]}
          rows={data.loaded.map((model) => ({
            key: model.id,
            cells: [
              <Button
                key="unload"
                variant="outline"
                size="sm"
                onClick={() => setUnloading(model)}
              >
                {t("settings.activity.unload")}
              </Button>,
              model.id,
              model.loaded_by ?? t("settings.activity.unknownUser"),
              model.shared_with.join(", "),
            ],
          }))}
        />
      );
    }
    if (view === "users") {
      return (
        <RecordTable
          headings={[
            t("settings.activity.user"),
            t("settings.activity.lastSeen"),
            t("settings.activity.requests"),
            t("settings.activity.errors"),
            t("settings.activity.tokens"),
            t("settings.activity.busyTime"),
          ]}
          rows={data.users
            .filter(
              (user) =>
                !filters.account_id || user.account_id === filters.account_id,
            )
            .map((user) => ({
              key: user.account_id,
              cells: [
                user.username,
                user.active
                  ? t("settings.activity.activeNow")
                  : when(user.last_seen_at),
                number(user.requests),
                number(user.errors),
                number(user.total_tokens),
                formatBusyTime(user.busy_ms),
              ],
            }))}
        />
      );
    }
    if (view === "usage") {
      return (
        <RecordTable
          headings={[
            t("settings.activity.model"),
            t("settings.activity.userCount"),
            t("settings.activity.requests"),
            t("settings.activity.errors"),
            t("settings.activity.tokens"),
            t("settings.activity.busyTime"),
          ]}
          rows={data.usage.map((row) => ({
            key: row.model,
            cells: [
              row.model,
              number(row.users),
              number(row.requests),
              number(row.errors),
              number(row.total_tokens),
              formatBusyTime(row.busy_ms),
            ],
          }))}
        />
      );
    }
    if (view === "requests") {
      return (
        <RecordTable
          headings={[
            // First, so it stays on screen when the table scrolls sideways.
            t("settings.activity.details"),
            t("settings.activity.time"),
            t("settings.activity.user"),
            t("settings.activity.model"),
            t("settings.activity.source"),
            t("settings.activity.status"),
            t("settings.activity.tokens"),
          ]}
          rows={data.requests.map((record) => ({
            key: record.id,
            cells: [
              <Button
                key="view"
                variant="outline"
                size="sm"
                onClick={() => {
                  fetchActivityRequest(record.id).then(setDetail).catch(fail);
                }}
              >
                {t("settings.activity.view")}
              </Button>,
              when(record.finished_at),
              who(record.username),
              record.model,
              source(record.via_api_key),
              record.status,
              number(record.total_tokens),
            ],
          }))}
        />
      );
    }
    if (view === "models") {
      return (
        <RecordTable
          headings={[
            t("settings.activity.time"),
            t("settings.activity.user"),
            t("settings.activity.model"),
            t("settings.activity.event"),
            t("settings.activity.status"),
          ]}
          rows={data.models.map((record) => ({
            key: record.id,
            cells: [
              when(record.finished_at),
              who(record.username),
              record.model,
              [record.event, record.reason].filter(Boolean).join(" · "),
              record.status,
            ],
          }))}
        />
      );
    }
    return (
      <RecordTable
        headings={[
          t("settings.activity.user"),
          t("settings.activity.source"),
          t("settings.activity.started"),
          t("settings.activity.lastSeen"),
        ]}
        rows={data.sessions.map((session) => ({
          key: `${session.account_id}:${session.via_api_key}:${session.started_at}`,
          cells: [
            who(session.username),
            source(session.via_api_key),
            when(session.started_at),
            when(session.last_seen_at),
          ],
        }))}
      />
    );
  }

  return (
    <SettingsSection
      title={t("settings.activity.recordsTitle")}
      action={
        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setReload((n) => n + 1)}
          >
            {t("settings.activity.refresh")}
          </Button>
          <Button
            variant="destructive"
            size="sm"
            onClick={() => setConfirmClear(true)}
          >
            {t("settings.activity.deleteAll")}
          </Button>
        </div>
      }
    >
      {resources?.enabled ? (
        <p className="py-2 text-muted-foreground text-sm">
          {t("settings.activity.cpu")} {Math.round(resources.cpu_percent ?? 0)}%
          · {t("settings.activity.memory")}{" "}
          {((resources.memory_used_bytes ?? 0) / 1024 ** 3).toFixed(1)} /{" "}
          {((resources.memory_total_bytes ?? 0) / 1024 ** 3).toFixed(1)} GiB
          {gpus.map((gpu, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: devices have a fixed order
            <span key={index}>
              {" "}
              · GPU {index}
              {gpu.gpu_utilization_pct == null
                ? ""
                : ` ${Math.round(gpu.gpu_utilization_pct)}%`}
              {gpu.vram_used_gb == null || gpu.vram_total_gb == null
                ? ""
                : ` ${gpu.vram_used_gb.toFixed(1)} / ${gpu.vram_total_gb.toFixed(1)} GiB`}
            </span>
          ))}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center justify-between gap-2 py-2">
        <div className="flex flex-wrap gap-1">
          {VIEWS.map((name) => (
            <Button
              key={name}
              size="sm"
              variant={view === name ? "secondary" : "ghost"}
              aria-pressed={view === name}
              onClick={() => setView(name)}
            >
              {t(`settings.activity.views.${name}`)}
            </Button>
          ))}
        </div>
        {view === "loaded" ? null : (
          <div className="flex flex-wrap gap-1">
            {PERIODS.map((period) => (
              <Button
                key={period}
                size="sm"
                variant={filters.days === period ? "secondary" : "ghost"}
                aria-pressed={filters.days === period}
                onClick={() => filter({ days: period })}
              >
                {t("settings.activity.lastDays", { days: period })}
              </Button>
            ))}
          </div>
        )}
      </div>
      {view === "loaded" ? null : (
        <div className="flex flex-wrap gap-2 pb-2">
          <FilterSelect
            label={t("settings.activity.user")}
            all={t("settings.activity.allUsers")}
            value={filters.account_id}
            options={(data?.users ?? []).map((user) => ({
              value: user.account_id,
              label: user.username,
            }))}
            onChange={(accountId) => filter({ account_id: accountId })}
          />
          {view === "sessions" ? null : (
            <FilterSelect
              label={t("settings.activity.model")}
              all={t("settings.activity.allModels")}
              value={filters.model}
              options={(data?.modelNames ?? []).map((name) => ({
                value: name,
                label: name,
              }))}
              onChange={(model) => filter({ model })}
            />
          )}
          {view === "sessions" || view === "models" ? null : (
            <>
              <FilterSelect
                label={t("settings.activity.source")}
                all={t("settings.activity.allSources")}
                value={filters.source}
                options={[
                  { value: "api", label: t("settings.activity.sourceApi") },
                  {
                    value: "studio",
                    label: t("settings.activity.sourceStudio"),
                  },
                ]}
                onChange={(source) => filter({ source })}
              />
              <FilterSelect
                label={t("settings.activity.status")}
                all={t("settings.activity.allStatuses")}
                value={filters.status}
                options={["completed", "error", "cancelled"].map((name) => ({
                  value: name,
                  label: name,
                }))}
                onChange={(status) => filter({ status })}
              />
            </>
          )}
        </div>
      )}
      {error ? <p className="py-2 text-destructive text-sm">{error}</p> : null}
      {table()}
      {view === "requests" && hasMore ? (
        <Button
          variant="outline"
          size="sm"
          className="mt-2"
          onClick={loadOlder}
        >
          {t("settings.activity.loadMore")}
        </Button>
      ) : null}
      <Dialog
        open={detail !== null}
        onOpenChange={(open) => !open && setDetail(null)}
      >
        <DialogContent className="max-h-[80dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{detail?.model}</DialogTitle>
            <DialogDescription>
              {detail
                ? [
                    who(detail.username),
                    when(detail.finished_at),
                    detail.endpoint,
                    detail.status,
                  ].join(" · ")
                : ""}
            </DialogDescription>
          </DialogHeader>
          {detail?.error ? (
            <p className="text-destructive text-sm">{detail.error}</p>
          ) : null}
          {(["prompt", "reply"] as const).map((part) =>
            detail?.[part] ? (
              <div key={part} className="space-y-1">
                <h3 className="font-medium text-sm">
                  {t(`settings.activity.${part}`)}
                </h3>
                {/* Text child only: recorded content is another user's input. */}
                <pre className="whitespace-pre-wrap break-words rounded-md bg-muted p-3 text-xs">
                  {detail[part]}
                </pre>
                {detail[`${part}_truncated`] ? (
                  <p className="text-muted-foreground text-xs">
                    {t("settings.activity.truncated")}
                  </p>
                ) : null}
              </div>
            ) : null,
          )}
          {detail && !detail.prompt && !detail.reply ? (
            <p className="text-muted-foreground text-sm">
              {t("settings.activity.noContent")}
            </p>
          ) : null}
        </DialogContent>
      </Dialog>
      <AlertDialog open={confirmClear} onOpenChange={setConfirmClear}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("settings.activity.deleteAll")}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t("settings.activity.deleteWarning")}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                deleteActivityRecords()
                  .then(() => setReload((n) => n + 1))
                  .catch(fail);
              }}
            >
              {t("settings.activity.delete")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={unloading !== null}
        onOpenChange={(open) => !open && setUnloading(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("settings.activity.unload")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("settings.activity.unloadWarning", {
                model: unloading?.id ?? "",
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (!unloading) return;
                unloadModel({ model_path: unloading.unload_id })
                  .then(() => setReload((n) => n + 1))
                  .catch(fail);
              }}
            >
              {t("settings.activity.unload")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsSection>
  );
}
