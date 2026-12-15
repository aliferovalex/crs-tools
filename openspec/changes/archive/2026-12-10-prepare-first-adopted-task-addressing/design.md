## Hypothesis

An inherited Task assignment follows the verified BusinessProcess.Task route. The compiler receives a temporary task with cleared assignments. The resulting CFE keeps those slots empty and inherits the values through the verified adoption binding.

The local Designer witness additionally gives an inherited addressing attribute an empty dimension and placeholder type and fill value in CFE. This is a difference from ordinary adopted attributes. The comparison must verify the whole row around those slots and the correct local UUID, name and main binding.

A main addressing attribute from a different owner, a dimension from a different collection or a remaining main UUID in the resulting CFE would falsify this rule. Unsupported native shapes fail during local preparation.
