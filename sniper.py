"""Retry launching an Oracle Cloud Always Free ARM instance until capacity appears.

GitHub Actions logs on public repos are public, so never print IPs, OCIDs or emails.
"""
import base64
import configparser
import os
import re
import smtplib
import sys
import time
from email.message import EmailMessage

import oci

SHAPE = "VM.Standard.A1.Flex"
NAME = os.environ.get("INSTANCE_NAME") or "free-arm"
OCPUS = float(os.environ.get("OCPUS") or 2)
MEMORY_GB = float(os.environ.get("MEMORY_GB") or 12)
BOOT_VOLUME_GB = int(os.environ.get("BOOT_VOLUME_GB") or 200)
UBUNTU_VERSION = os.environ.get("UBUNTU_VERSION") or "26.04"
# The SDK's ConnectTimeout is not a subclass of its RequestException.
NETWORK_ERRORS = (oci.exceptions.RequestException, oci.exceptions.ConnectTimeout)
RUN_SECONDS = 13 * 60
RETRY_SECONDS = 60
REQUIRED = ["OCI_CONFIG", "OCI_PRIVATE_KEY", "SSH_PUBLIC_KEY", "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD"]


class SetupError(Exception):
    """A problem that retrying cannot fix."""


def log(message):
    print(re.sub(r"ocid1\.[\w.\-]+", "[hidden]", str(message)), flush=True)


def set_output(name, value):
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a") as f:
            f.write(f"{name}={value}\n")


def load_config():
    missing = [name for name in REQUIRED if not os.environ.get(name, "").strip()]
    if missing:
        raise SetupError(f"Missing GitHub secrets: {', '.join(missing)}")
    if not os.environ["SSH_PUBLIC_KEY"].strip().startswith(("ssh-", "ecdsa-")):
        raise SetupError("SSH_PUBLIC_KEY must be the PUBLIC key (starts with ssh-ed25519 or ssh-rsa).")

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(os.environ["OCI_CONFIG"].strip())
    except configparser.Error:
        raise SetupError("OCI_CONFIG is not valid. Paste the whole preview, including [DEFAULT].") from None
    config = dict(parser["DEFAULT"])
    config.pop("key_file", None)
    config["key_content"] = os.environ["OCI_PRIVATE_KEY"].strip() + "\n"
    try:
        oci.config.validate_config(config)
        oci.signer.load_private_key(config["key_content"], None)
    except Exception:
        raise SetupError("OCI_CONFIG or OCI_PRIVATE_KEY is incomplete. Paste both again in full.") from None
    return config


def find_subnet(network, compartment):
    subnets = oci.pagination.list_call_get_all_results(network.list_subnets, compartment).data
    for subnet in subnets:
        if subnet.lifecycle_state == "AVAILABLE" and not subnet.prohibit_public_ip_on_vnic:
            return subnet.id
    raise SetupError("No public subnet found. Create one with Oracle's VCN wizard (see README).")


def find_image(compute, compartment):
    images = compute.list_images(
        compartment,
        operating_system="Canonical Ubuntu",
        operating_system_version=UBUNTU_VERSION,
        shape=SHAPE,
        sort_by="TIMECREATED",
        sort_order="DESC",
    ).data
    if not images:
        raise SetupError(f"No Ubuntu {UBUNTU_VERSION} ARM image found.")
    return images[0].id


def find_existing(compute, compartment):
    instances = oci.pagination.list_call_get_all_results(
        compute.list_instances, compartment, display_name=NAME
    ).data
    for instance in instances:
        if instance.lifecycle_state not in ("TERMINATING", "TERMINATED"):
            return instance
    return None


def cloud_init():
    # Make the instance name itself after NAME, so the shell prompt reads ubuntu@<name>.
    host = re.sub(r"[^a-z0-9-]", "-", NAME.lower()).strip("-") or "instance"
    config = f"#cloud-config\npreserve_hostname: false\nhostname: {host}\nfqdn: {host}\n"
    return base64.b64encode(config.encode()).decode()


def launch(compute, compartment, domain, subnet_id, image_id):
    models = oci.core.models
    return compute.launch_instance(
        models.LaunchInstanceDetails(
            compartment_id=compartment,
            availability_domain=domain,
            display_name=NAME,
            shape=SHAPE,
            shape_config=models.LaunchInstanceShapeConfigDetails(ocpus=OCPUS, memory_in_gbs=MEMORY_GB),
            source_details=models.InstanceSourceViaImageDetails(
                image_id=image_id, boot_volume_size_in_gbs=BOOT_VOLUME_GB
            ),
            create_vnic_details=models.CreateVnicDetails(subnet_id=subnet_id, assign_public_ip=True),
            metadata={
                "ssh_authorized_keys": os.environ["SSH_PUBLIC_KEY"].strip(),
                "user_data": cloud_init(),
            },
        ),
        retry_strategy=oci.retry.NoneRetryStrategy(),
    ).data


def try_once(compute, compartment, domains, subnet_id, image_id):
    # A launch that timed out may still have succeeded, so look before launching again.
    if existing := find_existing(compute, compartment):
        return existing
    for domain in domains:
        try:
            return launch(compute, compartment, domain, subnet_id, image_id)
        except oci.exceptions.ServiceError as e:
            if e.status < 500 and e.status not in (409, 429):
                raise
            log(f"Not yet: {e.message}")
    return None


def wait_for_ip(compute, network, compartment, instance_id):
    for _ in range(20):
        try:
            for attachment in compute.list_vnic_attachments(compartment, instance_id=instance_id).data:
                if attachment.lifecycle_state == "ATTACHED":
                    if ip := network.get_vnic(attachment.vnic_id).data.public_ip:
                        return ip
        except (oci.exceptions.ServiceError, *NETWORK_ERRORS):
            pass
        time.sleep(10)
    return None


def send_email(subject, body):
    address = os.environ["GMAIL_ADDRESS"].strip()
    message = EmailMessage()
    message["From"] = message["To"] = address
    message["Subject"] = subject
    message.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        try:
            smtp.login(address, "".join(os.environ["GMAIL_APP_PASSWORD"].split()))
        except smtplib.SMTPAuthenticationError:
            raise SetupError("Gmail rejected the login. Check GMAIL_ADDRESS and GMAIL_APP_PASSWORD.") from None
        smtp.send_message(message)


def report(compute, network, compartment, region, instance):
    ip = wait_for_ip(compute, network, compartment, instance.id)
    connect = f"ssh ubuntu@{ip}" if ip else "IP not ready yet: find it in the Oracle console."
    send_email(
        "Your Oracle ARM instance is ready",
        f"Name:      {instance.display_name}\n"
        f"Shape:     {SHAPE}, {OCPUS:g} OCPU, {MEMORY_GB:g} GB RAM\n"
        f"Disk:      {BOOT_VOLUME_GB} GB\n"
        f"Region:    {region}\n"
        f"Public IP: {ip or 'pending'}\n"
        f"Connect:   {connect}\n\n"
        f"Instance OCID: {instance.id}\n\n"
        "The first boot can take a few minutes. The sniper is switching itself off.\n",
    )


def run(test_only):
    config = load_config()
    compartment = config["tenancy"]
    compute = oci.core.ComputeClient(config)
    network = oci.core.VirtualNetworkClient(config)
    identity = oci.identity.IdentityClient(config)

    domains = [d.name for d in identity.list_availability_domains(compartment).data]
    subnet_id = find_subnet(network, compartment)
    image_id = find_image(compute, compartment)
    log("Oracle login, network and image: OK")

    if test_only:
        send_email("Instance Sniper test", "Setup works. You can now enable the sniper.\n")
        log("Test email sent. Nothing was launched.")
        return

    deadline = time.monotonic() + RUN_SECONDS
    while True:
        try:
            instance = try_once(compute, compartment, domains, subnet_id, image_id)
        except NETWORK_ERRORS:
            log("Not yet: network problem talking to Oracle")
            instance = None
        if instance:
            set_output("stop", "true")
            log("Instance created. Sending the details by email.")
            report(compute, network, compartment, config["region"], instance)
            return
        if time.monotonic() + RETRY_SECONDS > deadline:
            log("No capacity in this run. The next scheduled run will continue.")
            return
        time.sleep(RETRY_SECONDS)


def main():
    try:
        run(os.environ.get("TEST_ONLY") == "true")
    except SetupError as e:
        set_output("stop", "true")
        log(f"SETUP PROBLEM: {e}")
        return 1
    except oci.exceptions.ServiceError as e:
        if e.status in (400, 401, 403, 404):
            set_output("stop", "true")
            log(f"ORACLE REFUSED THE REQUEST: {e.status} {e.code}: {e.message}")
            return 1
        log(f"Temporary Oracle error: {e.status} {e.code}")
    except NETWORK_ERRORS:
        log("Temporary network problem talking to Oracle")
    except Exception as e:
        # Full tracebacks could leak account details into public logs.
        log(f"Unexpected error: {type(e).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
