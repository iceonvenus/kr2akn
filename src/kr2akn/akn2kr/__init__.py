"""AKN → Korean intermediate model decoders.

``decode_act`` and ``decode_judgment`` are the inverses of the emitters for the
fields that affect AKN output. They are used by ``kr2akn akn2kr`` and by the
roundtrip checker.
"""

from kr2akn.akn2kr.case import decode_judgment
from kr2akn.akn2kr.statute import decode_act

__all__ = ["decode_act", "decode_judgment"]
