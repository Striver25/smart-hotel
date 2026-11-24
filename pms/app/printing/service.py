"""Print queue: every slip is stored as a job, sent straight away, and can be retried."""
from __future__ import annotations

import socket
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Printer, PrintJob
from .escpos import Receipt


class PrintError(ValueError):
    pass


def send(printer: Printer, data: bytes, job_id: int, timeout: float = 4.0) -> None:
    if printer.connection == "network":
        if not printer.host:
            raise PrintError("Printer has no IP address")
        with socket.create_connection((printer.host, printer.port), timeout=timeout) as s:
            s.sendall(data)
    elif printer.connection == "file":
        folder = Path(printer.path or "print-out")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"job-{job_id:06d}.bin").write_bytes(data)
    else:
        raise PrintError(f"Unknown connection type {printer.connection}")


class PrintService:
    def __init__(self, db: Session, actor: str):
        self.db, self.actor = db, actor

    def printer_for(self, station: str) -> Printer | None:
        return self.db.scalar(select(Printer).where(Printer.station == station, Printer.active))

    def width_for(self, station: str) -> int | None:
        p = self.printer_for(station)
        return p.width if p else None

    def submit(self, station: str, kind: str, title: str, receipt: Receipt) -> PrintJob | None:
        """Queue and send. Returns None when no printer is set up for the station (printing is optional)."""
        p = self.printer_for(station)
        if not p:
            return None
        data = receipt.bytes()
        if not p.cash_drawer:
            data = data.replace(b"\x1bp\x00\x19\xfa", b"")       # no drawer on this printer: drop the kick
        job = PrintJob(printer=p, kind=kind, title=title, payload=data, preview=receipt.preview(), created_by=self.actor)
        self.db.add(job)
        self.db.flush()
        self._attempt(job)
        self.db.commit()
        return job

    def _attempt(self, job: PrintJob) -> None:
        job.attempts += 1
        try:
            send(job.printer, job.payload, job.id)
        except (OSError, PrintError) as e:
            job.status, job.error = "failed", str(e)[:300]
        else:
            job.status, job.error, job.printed_at = "printed", None, datetime.now(timezone.utc)

    def retry(self, job_id: int) -> PrintJob:
        job = self.db.get(PrintJob, job_id)
        if not job:
            raise PrintError("Print job not found")
        self._attempt(job)
        self.db.commit()
        return job

    def recent(self, limit: int = 30) -> list[PrintJob]:
        return list(self.db.scalars(select(PrintJob).order_by(PrintJob.id.desc()).limit(limit)))

    def printers(self) -> list[Printer]:
        return list(self.db.scalars(select(Printer).order_by(Printer.station)))

    def save_printer(self, *, name: str, station: str, connection: str, host: str | None, port: int,
                     path: str | None, width: int, cash_drawer: bool, printer_id: int | None = None) -> Printer:
        station = station.strip().lower()
        if not name.strip() or not station:
            raise PrintError("Name and station are required")
        if connection not in ("network", "file"):
            raise PrintError("Connection must be network or file")
        if connection == "network" and not (host or "").strip():
            raise PrintError("Enter the printer's IP address")
        if width not in (32, 42, 48):
            raise PrintError("Width must be 32 (58 mm) or 48 (80 mm) characters")
        p = self.db.get(Printer, printer_id) if printer_id else None
        clash = self.db.scalar(select(Printer).where(Printer.station == station))
        if clash and (not p or clash.id != p.id):
            raise PrintError(f"Station {station} already has a printer ({clash.name})")
        p = p or Printer()
        p.name, p.station, p.connection, p.host, p.port, p.path, p.width, p.cash_drawer = (
            name.strip(), station, connection, (host or "").strip() or None, port, (path or "").strip() or None, width, cash_drawer)
        self.db.add(p)
        self.db.commit()
        return p
