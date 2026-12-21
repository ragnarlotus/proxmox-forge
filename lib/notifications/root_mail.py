"""Submit plain-text mail through the existing Proxmox root-mail transport."""
import subprocess


def send_root_mail(subject, body):
    # Fixed recipients and validated subject prevent extra headers.
    if "\n" in subject or "\r" in subject:
        raise ValueError("invalid mail subject")
    message = (
        "To: root\n"
        f"Subject: {subject}\n"
        "MIME-Version: 1.0\n"
        "Content-Type: text/plain; charset=UTF-8\n"
        "Content-Transfer-Encoding: 8bit\n"
        "\n"
        + body
    )
    # Proxmox forwards local root mail using its configured system-mail
    # matchers and targets. -oi prevents a lone dot from terminating input.
    result = subprocess.run(
        ["sendmail", "-t", "-oi"], input=message, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise OSError(f"sendmail exited with status {result.returncode}")
