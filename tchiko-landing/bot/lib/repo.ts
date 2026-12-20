export const OWNER = "ZYNIQ-SOLUTIONS";
export const REPO = "Tchiko-Assistant-Sysadmin-companion";
export const REPO_FULL_NAME = `${OWNER}/${REPO}`;
export const DEFAULT_BRANCH = "main";
export const LANDING_INDEX = "landing/index.html";
export const RELEASE_WORKFLOW_NAME = "Release";

export const SEED_PATHS = [
  LANDING_INDEX,
  "CHANGELOG.md",
  "README.md",
  "docs/LIVE_MODE.md",
] as const;

export type RepoRef = {
  owner: string;
  repo: string;
};

export const WATCHED_REPO: RepoRef = { owner: OWNER, repo: REPO };

export function isWatchedRepo(fullName: string): boolean {
  return fullName.toLowerCase() === REPO_FULL_NAME.toLowerCase();
}

export function landingBranchFor(tag: string): string {
  const safe = tag.trim().replace(/[^A-Za-z0-9._-]+/g, "-");
  return `tchiko-landing/${safe}`;
}

export function isLandingPath(path: string): boolean {
  const normalized = path.replace(/^\/+/, "");
  if (normalized.includes("..") || normalized.includes("\\")) {
    return false;
  }
  return normalized === "landing" || normalized.startsWith("landing/");
}

export function releaseKvKey(tag: string): string {
  return `release:${tag}`;
}
