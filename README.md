# Tableau → Power BI / Fabric Migration Toolkit

For engineers migrating Tableau workbooks (`.twb` / `.twbx`) to a reviewable local
Power BI project (PBIP): a semantic model and report. Deterministic conversion and
GitHub Copilot agents help build, repair and compare the result with Tableau.

**Start in the GitHub Copilot App on Windows.** Use
[Migration Cockpit](.github/extensions/t2p-run-overview/README.md) to explore a Tableau site,
plan the migration and track progress. GitHub Copilot in **VS Code** is an alternative
if you prefer working in an editor.

> Unofficial personal/community proof of concept, not an official Microsoft, GitHub
> or Tableau product, nor sponsored, endorsed or maintained by them. Contributors
> act in a personal capacity.

![The Price of Prosperity: Tableau (left) and Power BI (right)](docs/showcase/assets/price-of-prosperity-1.png)

*The Price of Prosperity: Tableau (left), Power BI (right). [Source and details](docs/showcase/README.md#the-price-of-prosperity).*

## Get started

Open this repository as a local project in the **GitHub Copilot App**. Start a chat
in the project so Copilot can check the required tools. Then choose your starting point:

- **A Tableau site:** Ask **“Open Migration Cockpit.”** Review the connection before
  choosing **Assess entire site**. Opening the Cockpit alone doesn't start a scan.
- **[One workbook](docs/start-with-one-workbook.md):** Attach a `.twb` or `.twbx` and
  ask **“Migrate this to Power BI.”** Send any requested screenshots in the same chat.

In VS Code, open the repository folder and use Copilot Chat in Agent mode.
For [setup, automation or troubleshooting](docs/operator-runbook.md#start-here),
see the operator runbook. You don't need to type CLI commands to start in the App.

## Before you run

- **Environment:** Windows with Power BI Desktop, Git, GitHub Copilot CLI,
  Python 3.11+, `uv` and Node.js 20+. The conversion engine is a separately
  installed plugin; setup checks the required tools, plugins and MCP servers.
- **Expect a draft, not guaranteed fidelity.** Conversion success is not sign-off.
  Require independent comparison with Tableau, using real data for agreed numeric
  checks. Fabric deployment is a separate, explicit step.
- **Human stops remain human.** Sign-in, credentials and security/privacy approval
  dialogs need a person; agents must not bypass them.
- **Keep customer material private:** workbooks, rows, screenshots and secrets
  must not enter Git. Verify in-repo output paths are ignored; see
  [Security and privacy](SECURITY.md).

## Learn more

- [Before/after showcase](docs/showcase/README.md): public examples and their sources.
- [Capabilities and limitations](docs/capabilities-and-limitations.md): what needs verification.
- [Documentation map](docs/INDEX.md): operations, architecture and reference.
- [Contributing](CONTRIBUTING.md): development and review.

GitHub Copilot is the supported platform. Ports to other agent frameworks belong in
independently maintained forks.

[MIT license](LICENSE).
