import { defineTool } from "@grok/agent-sdk/tools";
import * as z from "zod/v4";
import { getLatestRelease, getReleaseByTag } from "../lib/release.js";

export default defineTool({
  description:
    "Read a published GitHub release for the Tchiko repository. Omit tag to use the latest release.",
  effect: "read",
  inputSchema: z.object({
    tag: z.string().optional().describe("Release tag such as v2.0.0. Omit for latest."),
  }),
  async execute({ tag }, ctx) {
    const octokit = await ctx.host.github.getOctokit();
    const release = tag === undefined || tag.trim() === ""
      ? await getLatestRelease(octokit)
      : await getReleaseByTag(octokit, tag.trim());
    if (release === undefined) {
      return { found: false, tag: tag ?? null };
    }
    return { found: true, ...release };
  },
});
