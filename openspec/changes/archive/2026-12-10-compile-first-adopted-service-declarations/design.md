## Evidence

Both service declarations omit session settings and the inherited URL or
namespace. Adding the missing fields to an adopted declaration still
fails in ibcmd-rs. The same fields in a temporary own declaration compile.
After installing the evidenced first-adoption registration, the compiler
bodies match the saved Designer samples.

## Approach

Verify class, UUID and name against the registered service in the main CF.
Project only first-adoption declarations whose single binding is the
service itself. Keep inherited XML omitted in the final tree. Reuse the
common first-adoption state builder, the existing projection for active
module overrides, and full reverse export. Reject a foreign provider
before publishing the candidate or package.
