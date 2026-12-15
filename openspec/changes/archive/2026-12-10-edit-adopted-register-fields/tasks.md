## Tasks

- [x] Reproduce the compiler rejection and verify the corresponding before and after CFE in Designer.
- [x] Extend the existing scoped preparation and inline lifecycle checks for register fields.
- [x] Verify adding and removing adopted fields, including retained native rows and an active module.
- [x] Verify adjacent preparation routes and synchronize the specifications.

## Result

The two packets add and remove one dimension and one resource in each of four retained registers. The attributes and register bindings remain unchanged. The information register also changes its comment. The packet comparison verified the target bodies and features, preservation of the active record-set module version and capture of the four registers only.

Designer 8.5.1.1529 applied both CFE images in an isolated database and exported matching native register bodies and XML. Preparation refused to remove a dimension UUID with an incoming relation from a retained object.

Six preparation regressions passed.
