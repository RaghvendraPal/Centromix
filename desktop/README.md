# Centromix Windows desktop build

The Windows installer runs the API and Streamlit UI as local loopback services inside a dedicated Electron window. It does not use Docker, PostgreSQL, Redis, Vault, or Bash. SQLite is embedded in the Python runtime; the database and application keys are stored in the signed-in Windows user's app-data directory, and the keys are protected with Windows DPAPI.

## Requirements to build

- Windows 10/11, x64
- Python 3.14 (the Windows `py` launcher must be installed)
- Node.js 20 LTS or newer with npm
- Internet access for the first dependency download

## Build the installer

From PowerShell at the repository root:

```powershell
.\desktop\build-windows.ps1
```

The script creates a local build virtual environment, installs the backend and UI dependencies plus PyInstaller, bundles the Python service and frontend assets in a temporary staging directory, then runs Electron Builder. The installer's `.exe` is written under `desktop\dist\`.

To build again after changing the app, run the same script. It uses `npm ci` and the checked-in lockfile for the Electron side. To create a clean build, remove only the generated `desktop\.venv`, `desktop\build`, `desktop\dist`, and `desktop\node_modules` folders first, then rerun the script.

## What users need

Users install the generated NSIS `.exe` and launch Centromix from the Start menu or desktop shortcut. They do not need Python, Node.js, Docker, or a separately installed SQLite service. Application data is kept under Electron's per-user app-data folder and is not removed by app upgrades. For compatibility with existing installs, the internal application ID and `verge-central-desktop` data directory retain their original names. Uninstalling the app does not intentionally delete this data.

This is an unsigned development build unless a Windows code-signing certificate is configured. Windows SmartScreen may show a warning until the installer is signed and reputation is established. The first account created on the sign-in page becomes an administrator. To add other accounts, sign in as an administrator and use **Admin > Users > Create user**, or enable **Allow self-registration** under **Admin > Integrations > General**.

## Live integrations

This edition does not include demo MCP services. Configure live servers under **Admin > Integrations**. When upgrading an earlier demo edition using the same Windows account, the app keeps its existing accounts, credentials and connection settings, removes the Webex demo selector, and disables the old Jira demo integration. The disabled Jira entry is retained so its settings are not deleted; it can be removed under **Installed**. Configure the live Webex server and sign in if required, and add a real Jira MCP separately.

For the Atlassian hosted MCP, set **Jira site URL or cloud ID for Attention and chat** in the installed integration settings, for example `https://your-site.atlassian.net`, and save. Attention scans that one site; chat also supplies it locally when an Atlassian tool requires `cloudId` and the assistant omits it. Jira summaries can fetch issues directly without first discovering accessible resources. This setting does not grant site or issue permissions, and does not make the separate Jira Issues page compatible with the hosted server.

Administrators can use **Focus View** in the sidebar. **Projects & Spaces** loads up to the first 100 accessible Jira projects and Confluence spaces per type from the connected hosted Atlassian MCP, and saves selected pins in the signed-in user's profile. It supports the direct listing tools or the server's `discover` and `executeRead` tools, when the corresponding read operations are advertised. Check the read-call approval box before loading if the integration requires tool confirmation; disabled tools and server authorization policies still apply. Select an HTTPS site URL (rather than a cloud ID) in the integration settings to get direct links. **Activity Feed** uses the existing Attention scan; it does not yet include Jira mentions or Confluence comments awaiting replies. **Daily Briefing** sends an on-demand request to the AI Assistant and requires a configured language model. Results depend on available MCP tools, permissions and model data settings.

The desktop edition uses local HTTP on loopback. External OAuth providers must permit the configured callback `http://127.0.0.1:8000/api/oauth/callback`; providers that require HTTPS or a registered public hostname need an OAuth-specific redirect strategy before use. Integrations that execute stdio MCP commands also need their external runtime installed and configured on that Windows machine.
