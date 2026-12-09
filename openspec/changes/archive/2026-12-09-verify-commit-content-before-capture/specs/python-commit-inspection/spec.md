## MODIFIED Requirements

### Requirement: Verify written packet content before capture

Strict commit inspection SHALL compare the native packet's written object inventory with the reviewed writes. It SHALL compare the SHA-256 of every decoded object body and every supplied active stream with the existing readback evidence before capture. The check SHALL use bounded, individual record reads and SHALL preserve the independent validation of packed stream versions.

#### Scenario: An object body or an active stream differs from the reviewed content

- **WHEN** a packet header and its packed stream versions match the reviewed values
- **AND** a written body or active stream has a different decoded SHA-256 from the review
- **THEN** local inspection SHALL report the object and field, including the stream key when applicable, before opening the repository session for planning
- **AND** the same mismatch SHALL prevent capture during commit execution

#### Scenario: The native packet has a different set of written objects

- **WHEN** the payload contains an extra object record or lacks a reviewed written record
- **THEN** strict inspection SHALL reject the packet before capture

#### Scenario: A stream is retained by version

- **WHEN** a stream is reviewed as retained and has no payload in the packet
- **THEN** strict inspection SHALL verify the retained native version against the packet header and externals and accept its absence from the payload
- **AND** strict inspection SHALL avoid requesting the retained stream content
- **AND** post-placement readback SHALL still verify the repository result

## ADDED Requirements

### Requirement: Проверка старых хешей сохраняемых потоков

Если старое доказательство содержит хеш содержимого сохраняемого потока,
CRS SHALL сверить его нативную версию и SHA-256 распакованных байтов
по адресному снимку исходного объекта на версии хранилища из плана.
Сверка SHALL выполняться при планировании и повторно перед захватом.

#### Scenario: Старое доказательство содержит неверный хеш сохраняемого потока

- **WHEN** поток не входит в полезную нагрузку пакета и в externals помечен как сохраняемый
- **AND** проверенный исходный снимок содержит другой SHA-256 распакованных байтов
- **THEN** CRS сообщает UUID объекта, поле `stream_sha256` и имя потока при планировании
- **AND** повторная проверка утверждённого плана прекращает попытку до захвата и отправки

#### Scenario: Старое доказательство подтверждается по источнику

- **WHEN** исходный снимок содержит ту же версию и содержимое сохраняемого потока
- **THEN** CRS продолжает штатную проверку без загрузки остальных потоков
