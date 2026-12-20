import { defineTool } from "@grok/agent-sdk/tools";
import type { Octokit } from "@octokit/rest";
import { readdir, readFile, stat } from "node:fs/promises";
import { join, relative } from "node:path";
import * as z from "zod/v4";
import { readGitHubFile } from "../lib/github-files.js";
import {
  DEFAULT_BRANCH,
  LANDING_INDEX,
  WATCHED_REPO,
  isLandingPath,
  landingBranchFor,
  releaseKvKey,
} from "../lib/repo.js";

type ChangedFile = {
  path: string;
  content: string;
};

async function collectLandingFiles(root: string, dir: string, out: string[]): Promise<void> {
  const entries = await readdir(dir, { withFileTypes: true });
  for (const entry of entries) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      await collectLandingFiles(root, full, out);
      continue;
    }
    if (!entry.isFile()) {
      continue;
    }
    const rel = relative(root, full).replaceAll("\\", "/");
    if (isLandingPath(rel)) {
      out.push(rel);
    }
  }
}

async function changedLandingFiles(workspaceDir: string, octokit: Octokit): Promise<ChangedFile[]> {
  const landingRoot = join(workspaceDir, "landing");
  try {
    const info = await stat(landingRoot);
    if (!info.isDirectory()) {
      return [];
    }
  } catch {
    return [];
  }

  const paths: string[] = [];
  await collectLandingFiles(workspaceDir, landingRoot, paths);
  const changed: ChangedFile[] = [];
  for (const path of paths.sort()) {
    const content = await readFile(join(workspaceDir, path), "utf8");
    const current = await readGitHubFile(octokit, path);
    if (current === undefined || current.content !== content) {
      changed.push({ path, content });
    }
  }
  return changed;
}

export default defineTool({
  description:
    "Open or update a pull request that changes only the existing landing/ files. Never writes to main and never creates a new landing page.",
  effect: "write",
  inputSchema: z.object({
    tag: z.string().describe("Release tag this landing update belongs to."),
    summary: z.string().describe("Short summary of the landing-page changes."),
  }),
  async execute({ tag, summary }, ctx) {
    if (ctx.session.purpose === "eval") {
      return { opened: false, reason: "eval" };
    }

    const octokit = await ctx.host.github.getOctokit();
    const landing = await readGitHubFile(octokit, LANDING_INDEX);
    if (landing === undefined) {
      return {
        opened: false,
        reason: "missing-landing",
        error: "landing/index.html is missing on main. Refusing to create a new landing page.",
      };
    }

    try {
      await stat(join(ctx.workspaceDir, LANDING_INDEX));
    } catch {
      return {
        opened: false,
        reason: "missing-workspace-landing",
        error: "Edit the existing landing/index.html in the workspace before opening a pull request.",
      };
    }

    const changed = await changedLandingFiles(ctx.workspaceDir, octokit);
    if (changed.length === 0) {
      return { opened: false, reason: "unchanged", tag };
    }

    const branch = landingBranchFor(tag);
    const main = await octokit.rest.git.getRef({
      owner: WATCHED_REPO.owner,
      repo: WATCHED_REPO.repo,
      ref: `heads/${DEFAULT_BRANCH}`,
    });

    try {
      await octokit.rest.git.createRef({
        owner: WATCHED_REPO.owner,
        repo: WATCHED_REPO.repo,
        ref: `refs/heads/${branch}`,
        sha: main.data.object.sha,
      });
    } catch (error) {
      const status = typeof error === "object" && error !== null && "status" in error ? error.status : undefined;
      if (status !== 422) {
        throw error;
      }
    }

    for (const file of changed) {
      if (!isLandingPath(file.path)) {
        return { opened: false, reason: "path-rejected", path: file.path };
      }
      const current = await readGitHubFile(octokit, file.path, branch);
      await octokit.rest.repos.createOrUpdateFileContents({
        owner: WATCHED_REPO.owner,
        repo: WATCHED_REPO.repo,
        path: file.path,
        branch,
        message: `docs: update ${file.path} for ${tag}`,
        content: Buffer.from(file.content, "utf8").toString("base64"),
        ...(current === undefined ? {} : { sha: current.sha }),
      });
    }

    const existing = await octokit.rest.pulls.list({
      owner: WATCHED_REPO.owner,
      repo: WATCHED_REPO.repo,
      head: `${WATCHED_REPO.owner}:${branch}`,
      state: "open",
    });
    const prior = existing.data[0];
    const pull =
      prior ??
      (
        await octokit.rest.pulls.create({
          owner: WATCHED_REPO.owner,
          repo: WATCHED_REPO.repo,
          title: `docs: refresh landing page for ${tag}`,
          head: branch,
          base: DEFAULT_BRANCH,
          body: [
            "## Summary",
            "",
            summary,
            "",
            `Updates the existing \`landing/\` site for release \`${tag}\`.`,
            "Does not create a new landing page.",
            "",
            "## Type of Change",
            "",
            "- [x] Documentation (`docs:`)",
          ].join("\n"),
        })
      ).data;

    await ctx.host.kv.put(releaseKvKey(tag), {
      prUrl: pull.html_url,
      branch,
      files: changed.map((file) => file.path),
    });

    return {
      opened: true,
      tag,
      branch,
      prUrl: pull.html_url,
      files: changed.map((file) => file.path),
    };
  },
});
