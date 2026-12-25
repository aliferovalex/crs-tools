"""Round-trip a synthetic omitted Configuration member without touching any repository."""
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.build import ibcmd_backend as backend
from crs_tools.changes import root_companion as feature
from crs_tools.exports import configuration_export
from crs_tools.formats import native_metadata as n
from crs_tools.formats.xml_qnames import DUMP_INFO, MD, XR
from crs_tools.repository import cf_versions as versions
from crs_tools.workspace import workspace_export as export
from xml.etree import ElementTree as ET


def uid():
    return str(uuid4())


def with_versions(image, **changes):
    rows = versions.versions(image['versions'])
    rows.update(changes)
    return dict(image,versions=versions.version_bytes({k:v for k,v in rows.items() if v is not None}))


class RootCompanionTests(TestCase):
    def setUp(self):
        self.root, self.group = uid(), uid()
        self.key, self.sibling = self.group+'.d', self.group+'.10'
        self.versions = {self.key:uid(),self.sibling:uid()}
        self.image = {'root':('{2,'+self.root+'}').encode(),self.root:b'{1}', 'version':b'{1,0}',
                      self.key:b'\xef\xbb\xbf{0,"YQ==","Yg=="}', self.sibling:b'opaque bytes'}
        self.image['versions'] = versions.version_bytes({k:uid() for k in [*self.image,'','versions']} | self.versions)
        self.sha = versions.digest(self.image[self.key])
        groups = {feature.configuration.ROOT_FEATURE_CLASS:self.group}
        reader = patch.object(feature.configuration,'contained_objects',return_value=groups)
        self.groups = reader.start()
        self.addCleanup(reader.stop)
        self.platform = '8.3.27.2342'
        self.missing = with_versions(self.image,**{self.key:None,self.sibling:uid()})
        del self.missing[self.key]

    def test_complete_result_and_packet_view_are_independent(self):
        for source in (self.image,self.missing):
            for generated in (True,False):
                with self.subTest(source=self.key in source,generated=generated):
                    result = with_versions(self.image if generated else self.missing,
                                           **{self.sibling:uid(),**({self.key:uid()} if generated else {})})
                    result[self.root] = b'{2}'
                    result[self.sibling] = b'independent edit'
                    if generated:
                        result[self.key] = b'\xef\xbb\xbf{0,"Yw==","ZA=="}'
                    before = result.copy()
                    proof = feature.coverage(result,self.root,self.platform)
                    self.assertEqual(bool(proof),generated)
                    if proof:
                        self.assertEqual(proof['sha256'],versions.digest(result[self.key]))
                    view = feature.packet_view(source,result,self.root,self.platform)
                    self.assertEqual(result,before)
                    self.assertEqual(view.get(self.key),source.get(self.key))
                    stamps = versions.versions(view['versions'])
                    self.assertEqual(stamps.get(self.key),versions.versions(source['versions']).get(self.key))
                    self.assertEqual(view[self.root],result[self.root])
                    self.assertEqual(view[self.sibling],result[self.sibling])
                    self.assertEqual(stamps[self.sibling],versions.versions(result['versions'])[self.sibling])

    def test_unchanged_root_retention_leaves_compiler_pair_and_version(self):
        records = {self.root:dict(path='Configuration.xml',files=[])}
        delta = Mock(records={self.key:self.root},objects={self.root:object()})
        for candidate in (self.missing,with_versions(self.image,**{self.key:uid()})):
            with patch.object(backend.compiled_image,'Delta',return_value=delta):
                result = backend.retain_unchanged_objects(self.image,candidate,records,records,{}, {}, {})
            self.assertEqual(result.get(self.key),candidate.get(self.key))
            stamps = versions.versions(backend.reassembled_versions(self.image,result))
            self.assertEqual(stamps.get(self.key),versions.versions(candidate['versions']).get(self.key))

    def test_source_and_compiler_integrity(self):
        def check(image):
            return feature.coverage(image,self.root,self.platform,externals=self.versions)
        self.assertEqual(check(self.image)['sha256'],self.sha)
        for change in (self.missing,with_versions(self.image,**{self.key:uid()})):
            with self.assertRaises(ValueError):
                check(change)
        for change in (dict(self.image,root=('{2,'+uid()+'}').encode()),
                       with_versions(self.image,**{self.key:None}),
                       with_versions(self.missing,**{self.key:uid()}),
                       dict(self.image,**{self.key:b'wrong'}),
                       dict(self.missing,**{uid()+'.d':self.image[self.key]})):
            with self.assertRaises(ValueError):
                feature.coverage(change,self.root,self.platform)
        self.groups.return_value[feature.configuration.ROOT_FEATURE_CLASS] = uid()
        with self.assertRaisesRegex(ValueError,'owner'):
            check(self.image)
        with self.assertRaisesRegex(ValueError,'owner'):
            feature.packet_view(self.image,self.missing,self.root,self.platform)

    def test_task_packet_cannot_drop_opaque_stream(self):
        root = self.root
        state = dict(root_id=root,objects={root:dict(local=uid(),externals=self.versions)})
        packet = dict(sources=[],packet=dict(new_ids=[],removed_ids=[]))
        target = {root:dict(local=uid(),externals={self.sibling:self.versions[self.sibling]})}
        index = Mock()
        index.select.return_value = []
        with patch.object(export.cache,'_inventory',return_value=(root,target,None)):
            with self.assertRaisesRegex(ValueError,'Configuration .d'):
                export._overlay(state,{},packet,index)

    def test_task_export_rejects_fabricated_or_reversioned_pair(self):
        packet = dict(sources=[],packet=dict(new_ids=[],removed_ids=[]))
        index = Mock()
        index.select.return_value = []
        for prior in ({},self.versions):
            state = dict(root_id=self.root,objects={self.root:dict(local=uid(),externals=prior)})
            target = {self.root:dict(local=uid(),externals={self.key:uid()})}
            with patch.object(export.cache,'_inventory',return_value=(self.root,target,None)):
                with self.assertRaisesRegex(ValueError,'Configuration .d'):
                    export._overlay(state,{},packet,index)

    def test_task_export_independently_checks_related_stream_version(self):
        packet = dict(sources=[],packet=dict(new_ids=[],removed_ids=[]))
        index = Mock()
        index.select.return_value = [(self.root,0,1,{self.sibling:2})]
        index.payloads = [None,n.compress(self.image[self.root]),n.compress(b'updated')]
        def apply(stamp):
            local = versions.versions(self.image['versions'])[self.root]
            state = dict(root_id=self.root,platform=self.platform,packed_entries={},
                         entries={k:versions.digest(v) for k,v in self.image.items()},
                         objects={self.root:dict(local=local,externals=self.versions)})
            wire = export.metadata.wire_version
            target = {self.root:dict(local=wire(local),original=wire(local),
                      externals={self.key:wire(self.versions[self.key]),self.sibling:wire(stamp)})}
            with patch.object(export.metadata,'documents'), patch.object(
                    export.cache,'_inventory',return_value=(self.root,target,None)):
                return export._overlay(state,dict(self.image),packet,index)
        with self.assertRaisesRegex(ValueError,'10 changed'):
            apply(self.versions[self.sibling])
        stamp = uid()
        packed = apply(stamp)
        self.assertNotIn(self.key,packed)
        self.assertEqual(n.inflate(packed[self.sibling]),b'updated')
        rows = versions.versions(n.inflate(packed['versions']))
        self.assertEqual(rows[self.key],self.versions[self.key])
        self.assertEqual(rows[self.sibling],stamp)

    def test_planner_allows_only_omission_of_the_declared_root_group(self):
        xml = f'<ConfigDumpInfo xmlns="{DUMP_INFO[1:-1]}" format="Hierarchical"/>'.encode()
        node = ET.Element(MD+'Configuration',uuid=self.root)
        group = ET.SubElement(ET.SubElement(node,MD+'InternalInfo'),XR+'ContainedObject')
        ET.SubElement(group,XR+'ClassId').text = feature.configuration.ROOT_FEATURE_CLASS
        ident = ET.SubElement(group,XR+'ObjectId')
        ident.text = self.group
        root = dict(id=self.root,kind='Configuration',node=node)
        header = [n.atom(0)]*12
        header[3] = n.atom(n.ZERO)
        header[11] = [n.atom(1),n.atom(self.key,True),n.atom(self.versions[self.key])]
        def verify():
            return configuration_export.baseline_versions(xml,{self.root:[header]},root=root)
        with patch.object(configuration_export,'source_versions',return_value={self.key:'1'*40,self.sibling:'2'*40}):
            with self.assertRaises(ValueError):
                verify()
        with patch.object(configuration_export,'source_versions',return_value={self.key:'1'*40}):
            verify()
            ident.text = uid()
            with self.assertRaises(ValueError):
                verify()
            ident.text = self.group
            header[3] = n.atom(uid())
            with self.assertRaises(ValueError):
                verify()
            header[3] = n.atom(n.ZERO)
            xml = xml.replace(b'/>',f'><Metadata id="{self.key}" configVersion="{"2"*40}"/></ConfigDumpInfo>'.encode())
            with self.assertRaises(ValueError):
                verify()
