import type { Octokit } from "@octokit/rest";
import { WATCHED_REPO } from "./repo.js";

export type ReleaseInfo = {
  tag: string;
  name: string;
  body: string;
  draft: boolean;
  prerelease: boolean;
  htmlUrl: string;
  publishedAt: string | null;
};

function asRelease(data: {
  tag_name: string;
  name?: string | null;
  body?: string | null;
  draft?: boolean;
  prerelease?: boolean;
  html_url: string;
  published_at?: string | null;
}): ReleaseInfo {
  return {
    tag: data.tag_name,
    name: data.name ?? data.tag_name,
    body: data.body ?? "",
    draft: data.draft === true,
    prerelease: data.prerelease === true,
    htmlUrl: data.html_url,
    publishedAt: data.published_at ?? null,
  };
}

export async function getReleaseByTag(
  octokit: Octokit,
  tag: string,
): Promise<ReleaseInfo | undefined> {
  try {
    const { data } = await octokit.rest.repos.getReleaseByTag({
      owner: WATCHED_REPO.owner,
      repo: WATCHED_REPO.repo,
      tag,
    });
    return asRelease(data);
  } catch (error) {
    if (typeof error === "object" && error !== null && "status" in error && error.status === 404) {
      return undefined;
    }
    throw error;
  }
}

export async function getLatestRelease(octokit: Octokit): Promise<ReleaseInfo | undefined> {
  try {
    const { data } = await octokit.rest.repos.getLatestRelease({
      owner: WATCHED_REPO.owner,
      repo: WATCHED_REPO.repo,
    });
    return asRelease(data);
  } catch (error) {
    if (typeof error === "object" && error !== null && "status" in error && error.status === 404) {
      return undefined;
    }
    throw error;
  }
}

export function tagFromReleasePayload(payload: unknown): string | undefined {
  if (typeof payload !== "object" || payload === null || !("release" in payload)) {
    return undefined;
  }
  const release = payload.release;
  if (typeof release !== "object" || release === null || !("tag_name" in release)) {
    return undefined;
  }
  return typeof release.tag_name === "string" ? release.tag_name : undefined;
}

export function isDraftReleasePayload(payload: unknown): boolean {
  if (typeof payload !== "object" || payload === null || !("release" in payload)) {
    return false;
  }
  const release = payload.release;
  return typeof release === "object" && release !== null && "draft" in release && release.draft === true;
}
