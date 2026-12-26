// SPDX-License-Identifier: AGPL-3.0-only
// Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  AUTH_SESSION_CLEARED_EVENT,
  AUTH_SESSION_STORED_EVENT,
  authFetch,
  getAuthToken,
  hasSettledAuthSession,
  sessionAccount,
} from "@/features/auth";
import { useT } from "@/i18n";
import "@/i18n/en/surfaces";
import { useEffect, useState } from "react";
import { type ActivityDisclosure, describeDisclosure } from "./disclosure";

const REFRESH_MS = 60_000;
const SEEN_KEY = "unsloth_activity_notice_seen:";

/** The signed-in managed account, or null for the owner and signed-out states. */
function noticeAccount(): string | null {
  if (!hasSettledAuthSession()) return null;
  const account = sessionAccount(getAuthToken());
  return account && !account.isOwner ? account.username : null;
}

function readSeen(username: string): string | null {
  try {
    return localStorage.getItem(SEEN_KEY + username);
  } catch {
    return null;
  }
}

/**
 * Tells a managed account what the owner can see. A button stays on screen while recording is on,
 * and the details open by themselves whenever they differ from what this user last acknowledged.
 */
export function ActivityNotice() {
  const t = useT();
  const [state, setState] = useState<{
    username: string;
    disclosure: ActivityDisclosure;
  } | null>(null);
  const [seen, setSeen] = useState<string | null>(null);
  const [opened, setOpened] = useState(false);

  useEffect(() => {
    let latest = 0;
    const refresh = async () => {
      const request = ++latest;
      const username = noticeAccount();
      if (!username) {
        setState(null);
        return;
      }
      if (document.visibilityState === "hidden") return;
      try {
        const response = await authFetch("/api/activity/disclosure");
        if (!response.ok) return;
        const disclosure = (await response.json()) as ActivityDisclosure;
        if (request !== latest || noticeAccount() !== username) return;
        setSeen(readSeen(username));
        setState({ username, disclosure });
      } catch {
        // Keep the last answer: a dropped request must not hide an active notice.
      }
    };
    const events = [
      AUTH_SESSION_STORED_EVENT,
      AUTH_SESSION_CLEARED_EVENT,
      "focus",
    ];
    for (const event of events) window.addEventListener(event, refresh);
    document.addEventListener("visibilitychange", refresh);
    const timer = window.setInterval(refresh, REFRESH_MS);
    void refresh();
    return () => {
      latest += 1;
      window.clearInterval(timer);
      for (const event of events) window.removeEventListener(event, refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);

  const notice = describeDisclosure(state?.disclosure ?? null);
  if (!state || !notice) return null;
  const signature = JSON.stringify(notice);

  const acknowledge = () => {
    try {
      localStorage.setItem(SEEN_KEY + state.username, signature);
    } catch {
      // Private mode: the dialog returns on the next launch, which errs toward telling them.
    }
    setSeen(signature);
    setOpened(false);
  };

  return (
    <>
      {/* Top centre: the bottom edge belongs to the composer. */}
      <Button
        variant="outline"
        size="sm"
        className="fixed top-[calc(var(--studio-titlebar-height,0px)+0.5rem)] left-1/2 z-40 -translate-x-1/2 rounded-full shadow-sm"
        onClick={() => setOpened(true)}
      >
        <span aria-hidden="true" className="size-2 rounded-full bg-amber-500" />
        {t("activityNotice.button")}
      </Button>
      <Dialog
        open={opened || seen !== signature}
        onOpenChange={(open) => (open ? setOpened(true) : acknowledge())}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("activityNotice.title")}</DialogTitle>
            <DialogDescription>{t("activityNotice.intro")}</DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 ps-5 text-sm">
            {notice.items.map((item) => (
              <li key={item}>{t(`activityNotice.items.${item}`)}</li>
            ))}
          </ul>
          <div className="space-y-1 text-muted-foreground text-sm">
            {notice.contentOnlyOnErrors && (
              <p>{t("activityNotice.failedOnly")}</p>
            )}
            {notice.metadataDays !== null && (
              <p>
                {t("activityNotice.keptFor", { days: notice.metadataDays })}
              </p>
            )}
            {notice.contentDays !== null && (
              <p>
                {t("activityNotice.contentKeptFor", {
                  days: notice.contentDays,
                })}
              </p>
            )}
          </div>
          <DialogFooter>
            <Button onClick={acknowledge}>
              {t("activityNotice.acknowledge")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
