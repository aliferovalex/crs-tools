"""Classify ibcmd-rs conversion failures and export diagnostics."""
import errno
import os


def _export_entries(report):
    export=report.get('export')
    storage=export.get('storage') if isinstance(export,dict) else None
    entries=storage.get('entries') if isinstance(storage,dict) else None
    return (row for row in entries if isinstance(row,dict)) if isinstance(entries,list) else ()


class CompilationRejected(ValueError):
    """A valid compiler report rejected the requested conversion."""
    def __init__(self,message,codes=(),report=None):
        super().__init__(message);self.codes=frozenset(codes);self.report=report

    @classmethod
    def from_report(cls,report):
        errors=report.get('errors')
        errors=errors if isinstance(errors,list) else ()
        codes=[row.get('code') for row in errors if isinstance(row,dict)]
        messages=[str(row.get('message',row) if isinstance(row,dict) else row) for row in errors]
        if report.get('command')=='export':
            dispositions={'failed','opaque'} if 'opaque_export_refused' in codes else {'failed'}
            messages.extend(row['message'] for row in _export_entries(report) if row.get('disposition') in dispositions
                            and isinstance(row.get('message'),str) and row['message'].strip())
        return cls('ibcmd failed: '+'\n'.join(dict.fromkeys(messages))[:2000],codes,report)


class ExportMismatch(ValueError):
    """The compiler reported success but did not preserve the full target."""


def require_export_disk_space(report):
    """Keep local I/O failures distinct from unavailable compiler representations."""
    disk_codes = (39, 112) if os.name == 'nt' else (errno.ENOSPC,)
    disk_suffixes = tuple(f'(os error {code})' for code in disk_codes)
    errors = report.get('errors')
    diagnostics = list(errors) if isinstance(errors, list) else []
    diagnostics.extend(row for row in _export_entries(report) if row.get('disposition') == 'failed')
    for row in diagnostics:
        message = row.get('message') if isinstance(row, dict) else None
        if isinstance(message, str) and message.rstrip().endswith(disk_suffixes):
            raise CompilationRejected('Insufficient disk space for XML export', ['insufficient_disk_space'], report)


class ExportUnavailable(ValueError):
    pass
