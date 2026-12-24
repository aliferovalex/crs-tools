"""Classify ibcmd-rs conversion failures and export diagnostics."""
import errno
import os
from pathlib import Path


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


def storage_inventory(report, cf, xml, expected, *, missing_root=False, recover_entries=False, refused_opaque=False):
    """Bind a partial export to its input, output and complete logical record set."""
    if (not isinstance(report,dict) or report.get('schema_version')!=1
            or report.get('command')!='export'
            or Path(report.get('input','')).resolve()!=cf.resolve()
            or Path(report.get('output_dir','')).resolve()!=xml.resolve()):
        raise ValueError('Partial export report belongs to another CF or directory')
    require_export_disk_space(report)
    export=report.get('export')
    storage=export.get('storage') if isinstance(export,dict) else None
    if not isinstance(storage,dict):
        raise ValueError('Partial export needs a complete storage report')
    rows=storage.get('entries')
    if storage.get('schema_version')!=1 or not isinstance(rows,list):
        raise ValueError('Partial export needs a complete storage report')
    errors=report.get('errors',[])
    if not isinstance(report.get('ok'),bool) or not isinstance(errors,list):
        raise ValueError('Invalid partial export report status')
    if refused_opaque:
        if len(errors)!=1 or not isinstance(errors[0],dict) or errors[0].get('code')!='opaque_export_refused':
            raise ValueError('Expected only the opaque export diagnostic')
    elif missing_root:
        codes = [item.get('code') if isinstance(item,dict) else None for item in errors]
        if codes != ['missing_root_descriptor'] and not (
                recover_entries and len(codes)==2 and 'missing_root_descriptor' in codes and 'entry_export_failed' in codes):
            raise ValueError('Expected only the missing root diagnostic')
    elif any(not isinstance(row,dict) or row.get('code')!='entry_export_failed' for row in errors):
        raise ValueError('Partial export has a non-entry compiler failure')
    entries={};counts=dict(supported=0,opaque=0,failed=0)
    for row in rows:
        if not isinstance(row,dict):
            raise ValueError('Invalid partial storage row')
        name=row.get('logical_key');status=row.get('disposition');outputs=row.get('outputs')
        if (name not in expected or name in entries or row.get('logical_name')!=name
                or row.get('part_count')!=1 or status not in counts or not isinstance(outputs,list)
                or not all(isinstance(path,str) for path in outputs) or len(outputs)!=len(set(outputs))):
            raise ValueError('Partial report inventory differs from native cache')
        entries[name]=row
        counts[status]+=1
    if (set(entries)!=expected or storage.get('logical_entries')!=len(entries)
            or storage.get('physical_entries')!=len(entries)
            or any(storage.get(k)!=v for k,v in counts.items())
            or report['ok']!=(counts['failed']==0 and not missing_root and not refused_opaque)
            or (refused_opaque and not counts['opaque'])
            or bool(counts['failed'])!=any(item.get('code')=='entry_export_failed' for item in errors)):
        raise ValueError('Partial storage report is incomplete or inconsistent')
    return entries,counts
