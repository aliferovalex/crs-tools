"""Подключение и чтение текущей версии по протоколу CRS."""
import hashlib
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET
from xml.parsers import expat

from crs_tools.repository.file_exchange import NS, RepositoryHTTPError, receive_rpc, receive_staged_rpc, stage_packet, tcp_parameters


DEPOT_INFO = 'DevDepot_depotInfo'
LATEST_VERSION = 'DevDepot_latestVerID'

# Only these numeric fields use element text in the 8.3.25 read protocol.
_TEXT_NUMBERS = {
    'DevDepot_devDepotVersions': {'crs:beginVerNum', 'crs:endVerNum'},
    'DevDepot_versionObjects': {'crs:verNum'},
    'DevDepot_devObjectsVersionEx': {'crs:verNum'},
    'DevDepot_updateObjects': {'crs:pos', 'crs:verNum', 'crs:selfVerNum'},
}


class AuthenticationError(ValueError):
    def __init__(self, http_status=None):
        self.http_status = http_status
        super().__init__('Repository rejected authentication')


class RepositoryAliasMismatch(ValueError):
    pass


def password_digest(password):
    return hashlib.md5(password.encode('utf-16-le'), usedforsecurity=False).hexdigest()


def repository_alias(url, configured=None):
    parts = urlsplit(url)
    if parts.scheme != 'tcp':
        return 'maincr' if configured is None else configured
    from_address = tcp_parameters(url)['repository']
    if from_address and configured is not None and configured != from_address:
        raise RepositoryAliasMismatch('Repository name does not match the TCP address')
    return (from_address or 'maincr') if configured is None else configured


def _request(method, alias, platform, username, password_hash, bind_id, build_params=None):
    root = ET.Element('crs:call', {'xmlns:crs': NS, 'alias': alias, 'name': method, 'version': platform})
    if username is not None:
        ET.SubElement(root, 'crs:auth', user=username, password=password_hash)
    if bind_id is not None:
        ET.SubElement(root, 'crs:bind', bindID=bind_id)
    params = ET.SubElement(root, 'crs:params')
    if build_params is not None:
        build_params(params)
        if method in _TEXT_NUMBERS and platform.startswith('8.3.25.'):
            for node in params.iter():
                if node.tag in _TEXT_NUMBERS[method]:
                    node.text = node.attrib.pop('value')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _reply(session, method):
    parser = expat.ParserCreate(namespace_separator='|')
    depth = 0
    path = []
    identifiers = {}
    version = None
    exception_depth = None
    rejected = False

    def start(tag, attrs):
        nonlocal depth, version, rejected, exception_depth
        namespace, _, name = tag.rpartition('|')
        depth += 1
        path.append(name if namespace == NS else None)
        if depth > 64:
            raise ValueError('Excessive repository XML nesting')
        if depth == 1:
            if namespace != NS or name not in ('call_return', 'call_exception'):
                raise ValueError('Invalid repository response root')
            rejected = name == 'call_exception'
        elif namespace == NS:
            if exception_depth is None and name in ('exc', 'exception'):
                exception_depth = depth
            if depth == 2 and method == DEPOT_INFO and name == 'ok':
                rejected |= attrs.get('value') in ('false', '0')
            if (method == DEPOT_INFO and name in ('depotID', 'rootID')
                    and path[:-1] == ['call_return', 'info', 'info']):
                identifiers[name] = attrs.get('value') if name not in identifiers else None
            if method == LATEST_VERSION and name == 'verID':
                if version is not None:
                    raise ValueError('Duplicate repository version')
                version = str(UUID(attrs.get('value', '')))

    def end(_tag):
        nonlocal depth, exception_depth
        path.pop()
        if depth == exception_depth:
            exception_depth = None
        depth -= 1

    def characters(text):
        nonlocal rejected
        if exception_depth is not None and text.strip():
            rejected = True

    def reject_doctype(*args):
        raise ValueError('Unexpected DTD in repository response')

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = reject_doctype
    try:
        session.receive(method, lambda chunk: parser.Parse(chunk, False), authenticated=method != DEPOT_INFO)
        parser.Parse(b'', True)
    except RepositoryHTTPError as error:
        if method == DEPOT_INFO and error.status in (401, 403):
            raise AuthenticationError(error.status) from None
        raise
    except expat.ExpatError:
        raise ValueError('Malformed repository response XML') from None
    if rejected:
        if method == DEPOT_INFO:
            raise AuthenticationError()
        raise ValueError('Repository returned an exception')
    if method == LATEST_VERSION and version is None:
        raise ValueError('Missing repository version')
    if method == DEPOT_INFO:
        return identifiers
    return version


class RepositorySession:
    def __init__(self, url, alias, platform, username, password, timeout):
        self._initialize(url, alias, platform, username, password_digest(password), timeout)

    @classmethod
    def from_password_digest(cls, url, alias, platform, username, digest, timeout):
        session = cls.__new__(cls)
        session._initialize(url, alias, platform, username, digest, timeout)
        return session

    def _initialize(self, url, alias, platform, username, digest, timeout):
        self.url = url
        self.alias = repository_alias(url, alias)
        self.platform = platform
        self.username = username
        self._password_hash = digest
        self.bind_id = str(uuid4())
        self._deadline = time.monotonic() + timeout

    def check_deadline(self):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Repository operation timed out')
        return remaining

    def _envelope(self, method, build_params, authenticated=True):
        return _request(method, self.alias, self.platform, self.username, self._password_hash,
                        self.bind_id if authenticated else None, build_params)

    def receive(self, method, write, build_params=None, *, authenticated=True, automatic_size=False):
        body = self._envelope(method, build_params, authenticated)
        receive_rpc(self.url, method, body, write, timeout=min(60, self.check_deadline()), automatic_size=automatic_size)
        self.check_deadline()

    def prepare_payload(self, method, build_params, path, checksum, directory):
        marker = b'<crs:data />'
        prefix, found, suffix = self._envelope(method, build_params).partition(marker)
        if not found or marker in suffix:
            raise ValueError('Commit request needs one empty data element')
        return stage_packet(path, checksum, directory, prefix + b'<crs:data>', b'</crs:data>' + suffix,
                            self.check_deadline)

    def receive_prepared(self, method, request, write):
        receive_staged_rpc(self.url, method, request, write, timeout=min(60, self.check_deadline()))
        self.check_deadline()

    def authenticate(self):
        self.depot_info_ids = {}
        self.depot_info_ids = _reply(self, DEPOT_INFO)

    def version(self):
        return _reply(self, LATEST_VERSION)


def direct_connection(data):
    try:
        session = RepositorySession(data['url'], data.get('alias'), data['platform'],
                                    data['user'], data['password'], 60)
    except RepositoryAliasMismatch:
        return dict(alias_mismatch=True, authorized=False)
    try:
        session.authenticate()
    except AuthenticationError as error:
        if error.http_status is not None:
            raise RepositoryHTTPError(error.http_status, DEPOT_INFO) from None
        return dict(alias_mismatch=False, authorized=False)
    return dict(alias_mismatch=False, authorized=True, alias=session.alias, digest=session._password_hash)
