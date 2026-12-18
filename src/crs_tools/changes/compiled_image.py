"""Classify the complete native CF difference independently of XML properties."""
from collections.abc import Mapping
from dataclasses import dataclass
from crs_tools.formats import native_metadata as s
from crs_tools.metadata import native_streams
from crs_tools.formats.cf_records import SERVICE_RECORDS


class ImageEdits(Mapping):
    """Keep record references for retained members and bytes for new members."""
    def __init__(self, base):
        self.base = base
        self.retained = {}
        self.updated = {}
        self.removed = set()

    def __iter__(self):
        yield from (name for name in self.base if name not in self.removed)
        yield from sorted((self.updated.keys() | self.retained.keys()) - self.base.keys())

    def __len__(self):
        return len(self.base) - len(self.removed) + len((self.updated.keys() | self.retained.keys()) - self.base.keys())

    def __contains__(self, name):
        return name in self.updated or name in self.retained or name in self.base and name not in self.removed

    def __getitem__(self, name):
        if name in self.removed:
            raise KeyError(name)
        if name in self.updated:
            return self.updated[name]
        return self.retained.get(name, self.base)[name]

    def __setitem__(self, name, raw):
        self.removed.discard(name)
        self.retained.pop(name, None)
        self.updated[name] = raw

    def discard(self, name):
        if name in self.base:
            self.removed.add(name)
        self.updated.pop(name, None)
        self.retained.pop(name, None)

    def retain(self, name, image):
        self.removed.discard(name)
        self.updated.pop(name, None)
        self.retained[name] = image

    def record_size(self, name):
        source = self.retained.get(name, self.base)
        if name in self.updated or name in self.removed or not hasattr(source, 'record_size'):
            return len(self[name])
        return source.record_size(name)

    def changes_records(self):
        return bool(self.removed or self.updated or self.retained)


def install_versioned_streams(image,streams,versions,*,removed=()):
    """Apply verified record changes without importing other records."""
    from crs_tools.repository import cf_versions

    current=cf_versions.versions(image['versions'])
    updates={key:raw for key,raw in streams.items()
             if current.get(key)!=versions[key] or key not in image or image[key]!=raw}
    removed=set(removed)
    if removed&streams.keys():
        raise ValueError('Cannot install and delete the same native record')
    if not updates and not any(key in image or key in current for key in removed):return image
    result=ImageEdits(image)
    for key in removed:
        result.discard(key)
        current.pop(key,None)
    for key,raw in updates.items():
        result[key]=raw
    result['versions']=cf_versions.version_bytes(current|{key:versions[key] for key in updates})
    return result


@dataclass(frozen=True)
class ObjectDelta:
    object_id: str
    operation: str
    body_changed: bool
    added_streams: tuple
    changed_streams: tuple
    removed_streams: tuple


class Delta:
    def __init__(self,before,after,source_ids,target_ids,objects,*,target_index=None):
        for name in ('root','version'):
            if before.get(name)!=after.get(name):raise ValueError('Compiler changed CF identity/format service record: '+name)
        source_ids=set(source_ids);target_ids=set(target_ids)
        all_ids=source_ids|target_ids
        owners={oid:oid for oid in all_ids}
        for oid,docs in objects.items():
            for identity in native_streams.identities(docs[0]):
                if identity in owners and owners[identity]!=oid:raise ValueError('Ambiguous native feature ownership: '+identity)
                owners[identity]=oid
            for name in docs[0][11][1::2]:
                name=s.val(name)
                if name in owners and owners[name]!=oid:raise ValueError('Ambiguous native stream ownership: '+name)
                owners[name]=oid
        # Target declarations must never explain an unowned source record.
        # Newly added inline features are absent from repository metadata;
        # their target body can prove ownership of newly compiled streams.
        def owner(name):return owners.get(name,owners.get(name.split('.',1)[0]))
        for name in before:
            if name not in SERVICE_RECORDS and owner(name) is None:
                raise ValueError('Unclassified native CF record: '+name)
        self.streams={oid:set() for oid in all_ids};self.objects={};self.records={}
        for name in before.keys()|after.keys():
            if name in SERVICE_RECORDS:continue
            oid=owner(name)
            if oid is None and target_index is not None:
                feature=name.split('.',1)[0]
                oid=target_index.owner_for_feature(feature)
                if oid is not None:
                    if oid not in target_ids:raise ValueError('Compiled feature owner is absent from target configuration')
                    owners[feature]=oid
            if oid is None:raise ValueError('Unclassified native CF record: '+name)
            if name!=oid:self.streams[oid].add(name)
            self.records[name]=oid
        for oid in sorted(all_ids):
            if oid in source_ids and oid not in before:raise ValueError('Missing source native object: '+oid)
            if oid in target_ids and oid not in after:raise ValueError('Missing target native object: '+oid)
            streams=self.streams[oid]
            if oid not in target_ids and (oid in after or any(name in after for name in streams)):
                raise ValueError('Deleted native object retains records: '+oid)
            if oid not in source_ids and (oid in before or any(name in before for name in streams)):
                raise ValueError('New native object already has source records: '+oid)
            added=tuple(sorted(name for name in streams if name not in before and name in after))
            removed=tuple(sorted(name for name in streams if name in before and name not in after))
            changed=tuple(sorted(name for name in streams if name in before and name in after and before[name]!=after[name]))
            body=before.get(oid)!=after.get(oid)
            if body or added or removed or changed:
                operation='create' if oid not in source_ids else 'delete' if oid not in target_ids else 'change'
                self.objects[oid]=ObjectDelta(oid,operation,body,added,changed,removed)
