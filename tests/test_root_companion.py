"""Round-trip a synthetic omitted Configuration member without touching any repository."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from crs_tools.changes import root_companion as feature
from crs_tools.exports import configuration_export
from crs_tools.formats import cf_records, native_metadata as n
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
        self.proof = self.bind(self.image)
        self.missing = with_versions(self.image,**{self.key:None,self.sibling:uid()})
        del self.missing[self.key]

    def bind(self, image):
        return feature.bind(image,self.root,'8.3.27.2342',self.versions,expected_sha=self.sha)

    def test_roundtrip_keeps_other_records_versions_and_compiler_representation(self):
        with TemporaryDirectory() as folder:
            candidate,output = Path(folder)/'input.cf',Path(folder)/'restored.cf'
            self.missing[self.root] = b'{2}'
            cf_records.write_cf(candidate,self.missing)
            with cf_records.open_compiler_image(candidate) as image:
                result = self.proof.restore(image)
                self.proof.write(output,result,image,packed=n.compress(self.image[self.key]))
            actual = cf_records.read_cf(output)
            self.assertIs(self.proof.restore(actual),actual)
            self.assertEqual(actual[self.key],self.image[self.key])
            self.assertEqual(actual[self.root],b'{2}')
            self.assertEqual(versions.versions(actual['versions']),versions.versions(self.missing['versions']) |
                             {self.key:self.versions[self.key]})
            self.assertEqual(cf_records.record_fingerprints(candidate)[0][self.sibling],
                             cf_records.record_fingerprints(output)[0][self.sibling])

    def test_incomplete_or_conflicting_result_rejected(self):
        other = uid()+'.d'
        for change in (dict(self.image,root=('{2,'+uid()+'}').encode()),
                       with_versions(self.image,**{self.key:uid()}),
                       with_versions(self.image,**{self.key:None}),
                       with_versions(self.missing,**{self.key:uid()}),
                       dict(self.image,**{self.key:b'wrong'}),
                       dict(self.missing,**{self.sibling:b'changed'}),
                       dict(self.missing,**{other:self.image[self.key]})):
            with self.assertRaises(ValueError):
                self.proof.restore(change)
        with self.assertRaisesRegex(ValueError,'Missing expected'):
            self.proof.restore(self.missing,verify_only=True)
        self.groups.return_value[feature.configuration.ROOT_FEATURE_CLASS] = uid()
        with self.assertRaisesRegex(ValueError,'owner'):
            self.proof.restore(self.missing)

    def test_wrong_source_and_absent_pair(self):
        self.assertIsNone(feature.bind(self.missing,self.root,self.proof.platform,{self.sibling:uid()}))
        for image in (self.missing, with_versions(self.image,**{self.key:uid()}),
                      dict(self.image,**{self.key:b'\xef\xbb\xbf{0,"Yw==","Yg=="}'})):
            with self.assertRaises(ValueError):
                self.bind(image)
        del self.versions[self.key]
        with self.assertRaises(ValueError):
            self.bind(self.image)

    def test_no_related_stream_is_also_a_bound_state(self):
        before = with_versions(self.image,**{self.sibling:None})
        del before[self.sibling],self.versions[self.sibling]
        proof = self.bind(before)
        with self.assertRaisesRegex(ValueError,'10 change'):
            proof.restore(self.missing)
        missing = with_versions(before,**{self.key:None})
        del missing[self.key]
        result = proof.restore(missing)
        self.assertEqual(result[self.key],self.image[self.key])
        self.assertNotIn(self.sibling,result)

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
