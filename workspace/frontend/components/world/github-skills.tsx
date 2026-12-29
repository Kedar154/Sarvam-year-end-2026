"use client";

import { useId, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Checkbox } from "./controls";
import { Shimmer } from "./shimmer";
import { BTN_PRIMARY_SM, BTN_SECONDARY_SM, INPUT, PILL_NEUTRAL, PILL_OK } from "./styles";
import { cn } from "@/lib/utils";

export type SkillLink = { repo: string; path: string; reason: string; url: string };

type ProposedSkill = {
  concept_id: string;
  name: string;
  path: string[];
  repo_count: number;
  accepted: boolean;
  evidence: SkillLink[];
};

type Scan = {
  scan_id: string;
  login: string;
  profile_url: string;
  repos_scanned: string[];
  repos_skipped: number;
  skills: ProposedSkill[];
};

async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`/api/sarvam/onboarding/github/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof data?.error === "string" ? data.error : "That did not work. Try again.");
  return data as T;
}

export function GithubSkills({ onAccepted, className }: { onAccepted?: () => void; className?: string }) {
  const queryClient = useQueryClient();
  const field = useId();
  const [profile, setProfile] = useState("");
  const [scan, setScan] = useState<Scan | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState<"scan" | "accept" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [added, setAdded] = useState(0);

  const act = async (kind: "scan" | "accept", work: () => Promise<void>) => {
    if (busy) return;
    setBusy(kind);
    setError(null);
    try {
      await work();
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : "That did not work. Try again.");
    } finally {
      setBusy(null);
    }
  };

  const runScan = () =>
    act("scan", async () => {
      setAdded(0);
      setScan(null);
      const found = await post<Scan>("scan", { profile });
      setScan(found);
      setChosen(found.skills.filter((skill) => !skill.accepted).map((skill) => skill.concept_id));
    });

  const accept = () =>
    act("accept", async () => {
      if (!scan) return;
      const { accepted } = await post<{ accepted: string[] }>("accept", { scan_id: scan.scan_id, concept_ids: chosen });
      setScan({ ...scan, skills: scan.skills.map((skill) => (accepted.includes(skill.concept_id) ? { ...skill, accepted: true } : skill)) });
      setChosen([]);
      setAdded(accepted.length);
      await queryClient.invalidateQueries({ queryKey: ["world", "experience"] });
      onAccepted?.();
    });

  const toggle = (id: string) => setChosen((ids) => (ids.includes(id) ? ids.filter((other) => other !== id) : [...ids, id]));

  return (
    <div data-github-skills="" className={cn("space-y-3", className)}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void runScan();
        }}
      >
        <label htmlFor={field} className="block text-w-xs font-semibold text-w-strong">GitHub profile</label>
        <div className="mt-1 flex gap-2">
          <input id={field} value={profile} onChange={(event) => setProfile(event.target.value)} placeholder="github.com/your-name" autoComplete="off" autoCapitalize="none" spellCheck={false} className={INPUT} />
          <button type="submit" disabled={!profile.trim() || busy !== null} className={cn(BTN_SECONDARY_SM, "shrink-0")}>
            {busy === "scan" ? <Shimmer>Scanning</Shimmer> : "Find skills"}
          </button>
        </div>
        <p className="mt-1 text-w-2xs text-w-muted">Reads public repositories only. You choose what to add.</p>
      </form>

      {error && <p role="alert" className="text-w-xs text-w-danger">{error}</p>}

      {scan && scan.skills.length === 0 && (
        <p role="status" className="text-w-xs text-w-muted">No skills to suggest from {scan.login}. Kalo looks at your own public repositories, not forks.</p>
      )}

      {scan && scan.skills.length > 0 && (
        <div className="space-y-2">
          <p className="text-w-xs text-w-muted">
            From {scan.repos_scanned.length} recent {scan.repos_scanned.length === 1 ? "repository" : "repositories"} by {scan.login}. These show what you have worked with, not how well you know it. Your skill rating does not change.
          </p>
          <ul aria-label="Skills found on GitHub" className="max-h-72 divide-y divide-w-line overflow-y-auto rounded-lg border border-w-line bg-w-paper">
            {scan.skills.map((skill) => (
              <li key={skill.concept_id} className="flex items-start gap-2.5 px-3 py-2">
                <Checkbox
                  id={`${field}-${skill.concept_id}`}
                  checked={skill.accepted || chosen.includes(skill.concept_id)}
                  disabled={skill.accepted || busy !== null}
                  onChange={() => toggle(skill.concept_id)}
                  className="mt-0.5"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-x-2">
                    <label htmlFor={`${field}-${skill.concept_id}`} className="text-w-sm font-medium text-w-strong">{skill.name}</label>
                    {skill.accepted ? <span className={PILL_OK}>Added</span> : skill.repo_count > 1 && <span className={PILL_NEUTRAL}>{skill.repo_count} repositories</span>}
                  </div>
                  <SkillLinks links={skill.evidence} />
                </div>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" onClick={() => void accept()} disabled={!chosen.length || busy !== null} className={BTN_PRIMARY_SM}>
              {busy === "accept" ? <Shimmer>Adding</Shimmer> : chosen.length ? `Add ${chosen.length} ${chosen.length === 1 ? "skill" : "skills"}` : "Add skills"}
            </button>
            {added > 0 && <span role="status" className="text-w-xs text-w-muted">Added to your skill map as provisional.</span>}
          </div>
        </div>
      )}
    </div>
  );
}

export function SkillLinks({ links }: { links: SkillLink[] }) {
  return (
    <ul className="mt-0.5 space-y-0.5 text-w-xs text-w-muted">
      {links.map((link) => (
        <li key={link.url} className="break-words">
          {link.reason}:{" "}
          <a href={link.url} target="_blank" rel="noreferrer" className="text-w-link underline underline-offset-2">{link.repo}/{link.path}</a>
        </li>
      ))}
    </ul>
  );
}
