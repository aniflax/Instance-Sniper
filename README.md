# Instance Sniper

Oracle Cloud's Always Free ARM instance (`VM.Standard.A1.Flex`) often fails with
"Out of host capacity". This project keeps trying for you on GitHub Actions overnight
(1:00-6:00 AM IST), when Oracle has spare capacity: it starts every 15 minutes, retries
about once a minute, emails you when the instance is created, and then switches itself off.

By default you get 2 OCPUs, 12 GB RAM, a 200 GB boot volume and Ubuntu 24.04.

## Setup

Using your own copy? Fork this repo first, then open the **Actions** tab and enable workflows.

### 1. Create a network in Oracle

Oracle console > **Networking > Virtual cloud networks > Actions > Start VCN Wizard >
Create VCN with Internet Connectivity**. Give it a name, keep the defaults, and create it
in the root compartment. Skip this if you already have a public subnet there.

### 2. Create an Oracle API key

Profile icon > **User settings > Tokens and keys > API keys > Add API key**.
Choose **Generate API key pair**, **download the private key**, then click **Add**.
Keep the *Configuration file preview* open: you need it in step 4.

### 3. Create a Gmail app password

Turn on 2-Step Verification, then create one at <https://myaccount.google.com/apppasswords>.

### 4. Add the secrets

In your GitHub repo: **Settings > Secrets and variables > Actions > New repository secret**.

| Name | Value |
| --- | --- |
| `OCI_CONFIG` | The whole configuration file preview, including `[DEFAULT]` |
| `OCI_PRIVATE_KEY` | The full contents of the downloaded `.pem` file |
| `SSH_PUBLIC_KEY` | Your SSH **public** key (the `.pub` file) |
| `GMAIL_ADDRESS` | The Gmail address that sends and receives the email |
| `GMAIL_APP_PASSWORD` | The 16-letter app password |

### 5. Test, then start

1. **Actions > 1 - Test my setup > Run workflow**. You should get a test email. Nothing is launched.
2. **Actions > 2 - Sniper**. Click **Enable workflow** if shown, then **Run workflow**.

## Optional settings

Add these under **Settings > Secrets and variables > Actions > Variables**.

| Name | Default |
| --- | --- |
| `INSTANCE_NAME` | `free-arm` |
| `OCPUS` | `2` |
| `MEMORY_GB` | `12` |
| `BOOT_VOLUME_GB` | `200` |
| `UBUNTU_VERSION` | `24.04` |

`INSTANCE_NAME` sets both the instance's display name in the Oracle console and its hostname,
so after you connect the shell prompt reads `ubuntu@<INSTANCE_NAME>` (e.g. `ubuntu@free-arm`).

The 200 GB boot volume uses the whole Always Free storage allowance, which is shared by all
your disks. If you already have other disks, set `BOOT_VOLUME_GB` lower (minimum 50).
Check Oracle's current Always Free limits before raising any of these.

## Good to know

- **Never commit keys or passwords.** They belong only in GitHub secrets. Logs hide IPs and account IDs.
- If an instance named `INSTANCE_NAME` already exists, the sniper reports that one and stops.
- If your setup is wrong, the sniper stops itself and the run log says what to fix. Fix it, then enable it again.
- GitHub can delay scheduled runs, and pauses schedules after 60 days without repo activity.
- Check that your use fits GitHub's and Oracle's terms. There is no guarantee of getting capacity.

## License

[MIT](LICENSE)
