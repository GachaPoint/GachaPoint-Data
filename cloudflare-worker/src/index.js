const WORKFLOW_BY_CRON = {
  "23 */3 * * *": "sync-codes.yml",
  "20 5 * * *": "sync-banners.yml",
};

const REPO_OWNER = "GachaPoint";
const REPO_NAME = "GachaPoint-Data";
const TARGET_REF = "main";

async function dispatchWorkflow(workflowFile, token) {
  const url = `https://api.github.com/repos/${REPO_OWNER}/${REPO_NAME}/actions/workflows/${workflowFile}/dispatches`;
  const response = await fetch(url, {
    method: "POST",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "gachapoint-data-cron-worker",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: TARGET_REF }),
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`Failed to dispatch ${workflowFile}: HTTP ${response.status} ${errorText}`);
  }
}

export default {
  async scheduled(event, env, ctx) {
    if (!env.GITHUB_PAT) {
      throw new Error("Missing GITHUB_PAT secret");
    }

    const workflowFile = WORKFLOW_BY_CRON[event.cron];
    if (!workflowFile) {
      throw new Error(`No workflow mapped for cron: ${event.cron}`);
    }

    ctx.waitUntil(dispatchWorkflow(workflowFile, env.GITHUB_PAT));
  },
};
