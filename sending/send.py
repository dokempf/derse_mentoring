"""Send the deRSE mentoring e-mails described by a CSV file.

The CSV contains one row per mentor/mentee pairing.  Each row produces two
messages: one rendered with ``mentor_email.txt.j2`` and one rendered with
``mentee_email.txt.j2``.
"""

from __future__ import annotations

import csv
import mimetypes
import smtplib
from email.message import EmailMessage
from email.utils import formatdate
from pathlib import Path
from typing import Iterable

import click
from jinja2 import Environment, FileSystemLoader, StrictUndefined


DEFAULT_SMTP_SERVER = "mail.urz.uni-heidelberg.de"
DEFAULT_SMTP_PORT = 587
TEMPLATE_DIRECTORY = Path(__file__).resolve().parent.parent / "templates"


def _string_value(value: object) -> str:
    """Keep CSV values as strings when building the template context."""
    return "" if value is None else str(value)


def load_rows(csv_file: Path) -> list[dict[str, str]]:
    """Read and normalise the mentoring CSV."""
    with csv_file.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file, skipinitialspace=True)
        if reader.fieldnames is None:
            raise click.ClickException("The CSV file does not contain a header row.")

        fieldnames = [field.strip() for field in reader.fieldnames]
        if len(set(fieldnames)) != len(fieldnames):
            raise click.ClickException("The CSV file contains duplicate column names.")

        rows = []
        for row in reader:
            rows.append(
                {
                    field: (row.get(original) or "").strip()
                    for original, field in zip(reader.fieldnames, fieldnames)
                }
            )
        return rows


def _context(row: dict[str, str], role: str) -> dict[str, object]:
    """Build the template context from the supported CSV fields."""
    supported_fields = {
        "mentor_firstname",
        "mentor_lastname",
        "mentor_email",
        "mentee_firstname",
        "mentee_lastname",
        "mentee_email",
        "contribution_url",
        "self_requested",
        "mentor_unsure",
    }
    context: dict[str, object] = {
        field: _string_value(row[field]) for field in supported_fields if field in row
    }
    context["role"] = role
    context["mentor"] = {
        "firstname": row.get("mentor_firstname", ""),
        "lastname": row.get("mentor_lastname", ""),
        "email": row.get("mentor_email", ""),
    }
    context["mentee"] = {
        "firstname": row.get("mentee_firstname", ""),
        "lastname": row.get("mentee_lastname", ""),
        "email": row.get("mentee_email", ""),
    }
    prefix = f"{role}_"
    context["firstname"] = row.get(prefix + "firstname", "")
    context["lastname"] = row.get(prefix + "lastname", "")
    context["email"] = row.get(prefix + "email", "")
    return context


def render_message(
    environment: Environment, template_name: str, row: dict[str, str], role: str
) -> tuple[str, str]:
    """Render one template and return its subject and normalised body."""
    # Render before splitting: Jinja expressions in the subject (including
    # conditionals that select different subject text) must be resolved first.
    rendered = environment.get_template(template_name).render(**_context(row, role))

    subject_line, separator, rendered_body = rendered.partition("\n")
    if not subject_line or not subject_line.lower().startswith("subject:"):
        raise click.ClickException(
            f"Template {template_name!r} must start with 'subject: '."
        )

    subject = subject_line.split(":", 1)[1].strip()
    if not subject:
        raise click.ClickException(f"Template {template_name!r} has an empty subject.")

    body_lines: list[str] = []
    previous_line_was_blank = True
    body_lines_source = rendered_body.splitlines() if separator else []
    for line in body_lines_source:
        line = line.rstrip()
        is_blank = not line.strip()
        if is_blank:
            if previous_line_was_blank:
                continue
            previous_line_was_blank = True
        else:
            previous_line_was_blank = False
        body_lines.append(line)

    while body_lines and not body_lines[-1].strip():
        body_lines.pop()

    return subject, "\n".join(body_lines)


def _required_columns(rows: Iterable[dict[str, str]]) -> None:
    required = {
        "mentor_firstname",
        "mentor_lastname",
        "mentor_email",
        "mentee_firstname",
        "mentee_lastname",
        "mentee_email",
    }
    if not rows:
        raise click.ClickException("The CSV file does not contain any data rows.")
    missing = required - set(rows[0])
    if missing:
        raise click.ClickException(
            "The CSV file is missing required columns: " + ", ".join(sorted(missing))
        )


def _show_dry_run(messages: list[EmailMessage]) -> None:
    """Interactively inspect rendered messages without sending them."""
    index = 0
    while True:
        click.clear()
        message = messages[index]
        click.echo(f"Dry run — message {index + 1} of {len(messages)}")
        click.echo("=" * 72)
        click.echo(f"From: {message['From']}")
        click.echo(f"To: {message['To']}")
        if message["Cc"]:
            click.echo(f"Cc: {message['Cc']}")
        click.echo(f"Subject: {message['Subject']}")
        click.echo(f"Date: {message['Date']}")
        attachments = [
            part.get_filename()
            for part in message.iter_attachments()
            if part.get_filename()
        ]
        if attachments:
            click.echo(f"Attachments: {', '.join(attachments)}")
        click.echo("-" * 72)
        body = message.get_body(preferencelist=("plain",))
        if body is not None:
            click.echo(body.get_content(), nl=False)
        click.echo("\n" + "=" * 72)
        click.echo("Use ←/↑ for previous, →/↓ for next, q or Esc to exit.")

        key = click.getchar()
        if key in {"q", "Q", "\x1b"}:
            click.clear()
            return
        if key in {"\x1b[C", "\x1b[B", "n", " "}:
            index = (index + 1) % len(messages)
        elif key in {"\x1b[D", "\x1b[A", "p"}:
            index = (index - 1) % len(messages)


def send_messages(
    rows: list[dict[str, str]],
    *,
    sender: str,
    smtp_server: str,
    smtp_port: int,
    smtp_username: str | None,
    smtp_password: str | None,
    cc: tuple[str, ...],
    guidelines: Path,
    template_directory: Path = TEMPLATE_DIRECTORY,
    dry_run: bool = False,
) -> int:
    """Render and send all messages, returning the number of messages sent."""
    environment = Environment(
        loader=FileSystemLoader(template_directory),
        undefined=StrictUndefined,
        autoescape=False,
    )
    guidelines_data = guidelines.read_bytes()
    content_type, _ = mimetypes.guess_type(guidelines.name)
    maintype, subtype = (content_type or "application/octet-stream").split("/", 1)

    messages: list[EmailMessage] = []
    for row_number, row in enumerate(rows, start=2):
        for role, template, recipient_column in (
            ("mentor", "mentor_email.txt.j2", "mentor_email"),
            ("mentee", "mentee_email.txt.j2", "mentee_email"),
        ):
            recipient = row.get(recipient_column, "")
            if not recipient:
                raise click.ClickException(
                    f"CSV row {row_number} has no {recipient_column} address."
                )
            message = EmailMessage()
            message["From"] = sender
            message["To"] = recipient
            if cc:
                message["Cc"] = ", ".join(cc)
            subject, body = render_message(environment, template, row, role)
            message["Subject"] = subject
            message["Date"] = formatdate(localtime=True)
            message.set_content(body)
            message.add_attachment(
                guidelines_data,
                maintype=maintype,
                subtype=subtype,
                filename=guidelines.name,
            )
            messages.append(message)

    if dry_run:
        _show_dry_run(messages)
        return 0

    with smtplib.SMTP(smtp_server, smtp_port) as smtp:
        smtp.starttls()
        if smtp_username:
            smtp.login(smtp_username, smtp_password or "")
        for message in messages:
            smtp.send_message(message)
            click.echo(f"Sent '{message['Subject']}' to {message['To']}")
    return len(messages)


@click.command()
@click.argument("csv_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--from-email", "sender", required=True, help="Address used in the From header.")
@click.option("--smtp-server", default=DEFAULT_SMTP_SERVER, show_default=True)
@click.option("--smtp-port", default=DEFAULT_SMTP_PORT, type=click.IntRange(1, 65535), show_default=True)
@click.option("--smtp-username", envvar="SMTP_USERNAME", help="SMTP login; omit for an unauthenticated server.")
@click.option("--smtp-password", envvar="SMTP_PASSWORD", hide_input=True, help="SMTP password (prompted if needed).")
@click.option("--cc", multiple=True, help="Address to put in CC; may be supplied more than once.")
@click.option(
    "--guidelines",
    required=True,
    type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path),
    help="File to attach to every email.",
)
@click.option("--template-directory", type=click.Path(exists=True, file_okay=False, path_type=Path), default=TEMPLATE_DIRECTORY, show_default=True)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Browse rendered messages interactively without connecting to SMTP.",
)
def main(
    csv_file: Path,
    sender: str,
    smtp_server: str,
    smtp_port: int,
    smtp_username: str | None,
    smtp_password: str | None,
    cc: tuple[str, ...],
    guidelines: Path,
    template_directory: Path,
    dry_run: bool,
) -> None:
    """Send mentor and mentee e-mails for CSV_FILE."""
    rows = load_rows(csv_file)
    _required_columns(rows)
    if smtp_username and smtp_password is None and not dry_run:
        smtp_password = click.prompt("SMTP password", hide_input=True)
    send_messages(
        rows,
        sender=sender,
        smtp_server=smtp_server,
        smtp_port=smtp_port,
        smtp_username=smtp_username,
        smtp_password=smtp_password,
        cc=cc,
        guidelines=guidelines,
        template_directory=template_directory,
        dry_run=dry_run,
    )


if __name__ == "__main__":
    main()
