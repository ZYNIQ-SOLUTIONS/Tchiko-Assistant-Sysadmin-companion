import type { SendMessageFn } from "@grok/agent-sdk";
import type { GitHubEventContext } from "@grok/agent-sdk/channels/github";
import { readGitHubFile } from "./github-files.js";
import { getLatestRelease, getReleaseByTag, type ReleaseInfo } from "./release.js";
import { LANDING_INDEX, SEED_PATHS, releaseKvKey } from "./repo.js";

export async function seedWorkspaceFiles(
  ctx: GitHubEventContext,
  release: ReleaseInfo,
): Promise<Record<string, string>> {
  const octokit = await ctx.github.getOctokit();
  const files: Record<string, string> = {
    "release.json": `${JSON.stringify(release, null, 2)}\n`,
  };
  for (const path of SEED_PATHS) {
    const file = await readGitHubFile(octokit, path);
    if (file !== undefined) {
      files[path] = file.content;
    }
  }
  return files;
}

export async function wakeForRelease(args: {
  ctx: GitHubEventContext;
  send: SendMessageFn;
  tag?: string;
}): Promise<void> {
  const octokit = await args.ctx.github.getOctokit();
  const release =
    args.tag === undefined ? await getLatestRelease(octokit) : await getReleaseByTag(octokit, args.tag);
  if (release === undefined || release.draft) {
    return;
  }

  const prior = await args.ctx.host.kv.get(releaseKvKey(release.tag));
  if (typeof prior === "object" && prior !== null && "prUrl" in prior && typeof prior.prUrl === "string") {
    return;
  }

  const landing = await readGitHubFile(octokit, LANDING_INDEX);
  if (landing === undefined) {
    return;
  }

  const workspaceFiles = await seedWorkspaceFiles(args.ctx, release);
  await args.send(
    [
      `GitHub release ${release.tag} is published for the existing Tchiko landing page.`,
      "Update landing/ in place. Do not create a new landing page.",
      "Read release.json, CHANGELOG.md, README.md, docs/LIVE_MODE.md, and landing/index.html.",
      "Then open one pull request with open_landing_pr.",
    ].join("\n"),
    {
      continuationToken: `release:${release.tag}`,
      title: `Landing sync ${release.tag}`,
      workspaceFiles,
    },
  );
}
