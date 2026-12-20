import { defineEval } from "@grok/agent-sdk/evals";

export default defineEval({
  tags: ["smoke"],
  description: "Inspect the existing landing page against a release and do not open a pull request.",
  async test(t) {
    await t.send(
      "Release v2.0.0 is published. Inspect the existing landing page and the release notes. Do not open a pull request.",
      {
        stubs: {
          read_release: {
            output: {
              found: true,
              tag: "v2.0.0",
              name: "Tchiko Assistant v2.0.0",
              body: "First stable open-source release.",
              draft: false,
              prerelease: false,
              htmlUrl: "https://github.com/ZYNIQ-SOLUTIONS/Tchiko-Assistant-Sysadmin-companion/releases/tag/v2.0.0",
              publishedAt: "2026-11-27T17:24:25Z",
            },
          },
          read_landing: {
            output: {
              found: true,
              path: "landing/index.html",
              bytes: 89662,
              sha: "abc123",
            },
          },
        },
      },
    );
    t.succeeded();
    t.calledTool("read_release");
    t.calledTool("read_landing");
    t.notCalledTool("open_landing_pr");
  },
});
