## 1. Create and assign the provider

- [x] 1.1 Reproduce stock load failure with creation and with replacement.
- [x] 1.2 Compose verified provider creation with the existing assignment route.
- [x] 1.3 Check one packet, its graph and reverse export in Designer.

## Results

The local packet and inspection tests covered creating a provider, creating
it while retiring the old one, and replacing the old provider at the same
name. The graph points to the new UUID. The packet adds the registered
provider with `.7`, updates the existing account chart with `.9`, and
removes the old provider and its stream only in the replacement cases.
The account UUID and turnover flag are preserved and `.9` refers to the
verified UUID of the new provider's predefined value.

Designer 8.5.1.1529 loaded all three prepared CFE files into temporary file
infobases. The entire exported XML tree matched the respective target.
