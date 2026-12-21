import type { FeatureInput } from "./api";

type TitleSource = {
  id: string;
  mode?: string;
  title?: string | null;
  run_title?: string;
  graph_id?: string | null;
  graph_name?: string | null;
  openspec_change?: string | null;
  lineage?: { kind: string } | null;
  god_attempts?: number;
  super_god_mode?: boolean;
  project?: { id?: string } | null;
  inputs?: { _sdlc_feature?: FeatureInput };
};

function slug(value: string | null | undefined, fallback: string) {
  const result = (value ?? "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return result.slice(0, 80).replace(/-+$/g, "") || fallback;
}

export function runHeading(source: TitleSource): string {
  const feature = source.inputs?._sdlc_feature;
  const title = feature?.spec?.title?.trim() || source.title?.trim();
  if (title) return title;
  const raw = source.run_title?.trim();
  if (raw) {
    const parts = raw.split("/");
    const storedTitle = parts.slice(1, -2).join("/").trim();
    if (storedTitle) return storedTitle;
    if (parts.length === 1) return raw;
  }
  return source.graph_name || source.graph_id || "Workflow run";
}

export function runProjectName(source: TitleSource): string {
  const feature = source.inputs?._sdlc_feature;
  return feature?.project ?? source.project?.id ?? "local";
}

export function runDisplayTitle(source: TitleSource): string {
  if (source.run_title) return source.run_title;
  const feature = source.inputs?._sdlc_feature;
  const lineageType = source.lineage
    ? ({ proceed: "proceed", retry: "retry", resume: "resume" }[source.lineage.kind] ?? source.lineage.kind)
    : undefined;
  let runType = source.mode ?? "run";
  if (feature) {
    if (feature.bugfix) runType = "bugfix";
    else if (feature.super_god_mode) runType = "super-god-mode";
    else if ((feature.god_attempts ?? 0) > 0) runType = "god-mode";
    else if (feature.retry_of) runType = "retry";
    else if (feature.proceed) runType = "proceed";
    else if (feature.resume) runType = "resume";
    else runType = "feature";
  } else if (source.mode === "feature") {
    if (source.super_god_mode) runType = "super-god-mode";
    else if ((source.god_attempts ?? 0) > 0) runType = "god-mode";
    else if (lineageType) runType = lineageType;
    else runType = "feature";
  }
  const featureName = source.openspec_change ?? feature?.openspec_source?.change
    ?? source.title ?? feature?.spec?.title ?? source.graph_id ?? "run";
  const project = feature?.project ?? source.project?.id ?? "local";
  return [slug(project, "project"), slug(featureName, "run"), slug(runType, "run"), source.id.slice(0, 8)].join("/");
}
