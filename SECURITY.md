# Security

## What the lab protects, and what it does not

Each agent runs in its own Docker Sandboxes VM, with no host folder unless you share one. Tools run on your computer only if `lab.json` lists them and, for the ones that ask, you approve them in a terminal. Details and the list of limits: [docs/DOCUMENTATION.md](docs/DOCUMENTATION.md#11-security-model-and-limits).

In short, you are trusting Docker Sandboxes for the VM, network and folder boundaries, every gateway server you configure, and every program running as you on your computer. Commands inside a VM are not supervised, text returned by a server is untrusted, and the audit log is not tamper-proof.

## Supported versions

Only the latest release.

## Reporting a vulnerability

Please do not open a public issue. Report it privately with the **Report a vulnerability** button, under the **Security** tab of [jbobin/agent-lab](https://github.com/jbobin/agent-lab/security), with the steps to reproduce it and the version (`agentlab --version`).

The most useful reports are ways for an agent inside a sandbox to approve its own request, reach Grafana or the lab's files, make the lab run a command you did not list, or read a secret.
