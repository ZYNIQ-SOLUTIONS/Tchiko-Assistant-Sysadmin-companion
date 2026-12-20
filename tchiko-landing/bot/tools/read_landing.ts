import { defineTool } from "@grok/agent-sdk/tools";
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import * as z from "zod/v4";
import { readGitHubFile } from "../lib/github-files.js";
import { LANDING_INDEX } from "../lib/repo.js";

export default defineTool({
  description:
    "Read the existing landing/index.html from main and copy it into the session workspace. Fails if the landing page is missing.",
  effect: "read",
  inputSchema: z.object({}),
  async execute(_input, ctx) {
    const octokit = await ctx.host.github.getOctokit();
    const file = await readGitHubFile(octokit, LANDING_INDEX);
    if (file === undefined) {
      return {
        found: false,
        path: LANDING_INDEX,
        error: "The existing landing page is missing. Do not create a new one.",
      };
    }
    const workspacePath = join(ctx.workspaceDir, LANDING_INDEX);
    await mkdir(dirname(workspacePath), { recursive: true });
    await writeFile(workspacePath, file.content, "utf8");
    return {
      found: true,
      path: LANDING_INDEX,
      bytes: Buffer.byteLength(file.content, "utf8"),
      sha: file.sha,
    };
  },
});
