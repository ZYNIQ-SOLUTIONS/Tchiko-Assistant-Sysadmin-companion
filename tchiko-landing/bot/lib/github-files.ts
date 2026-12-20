import type { Octokit } from "@octokit/rest";
import { DEFAULT_BRANCH, WATCHED_REPO } from "./repo.js";

export type GitHubFile = {
  path: string;
  content: string;
  sha: string;
};

function isNotFound(error: unknown): boolean {
  return typeof error === "object" && error !== null && "status" in error && error.status === 404;
}

export async function readGitHubFile(
  octokit: Octokit,
  path: string,
  ref: string = DEFAULT_BRANCH,
): Promise<GitHubFile | undefined> {
  try {
    const { data } = await octokit.rest.repos.getContent({
      owner: WATCHED_REPO.owner,
      repo: WATCHED_REPO.repo,
      path,
      ref,
    });
    if (Array.isArray(data) || data.type !== "file" || data.encoding !== "base64") {
      return undefined;
    }
    return {
      path,
      content: Buffer.from(data.content, "base64").toString("utf8"),
      sha: data.sha,
    };
  } catch (error) {
    if (isNotFound(error)) {
      return undefined;
    }
    throw error;
  }
}

export async function listGitHubDir(
  octokit: Octokit,
  path: string,
  ref: string = DEFAULT_BRANCH,
): Promise<Array<{ path: string; type: string }>> {
  try {
    const { data } = await octokit.rest.repos.getContent({
      owner: WATCHED_REPO.owner,
      repo: WATCHED_REPO.repo,
      path,
      ref,
    });
    if (!Array.isArray(data)) {
      return [];
    }
    return data.map((item) => ({ path: item.path, type: item.type }));
  } catch (error) {
    if (isNotFound(error)) {
      return [];
    }
    throw error;
  }
}
