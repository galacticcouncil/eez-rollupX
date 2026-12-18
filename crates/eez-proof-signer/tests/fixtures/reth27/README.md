# Frozen engine comparison

These public test genesis files are the inputs used by the frozen Reth 2.7
observation and mutable gas vectors. They were copied byte-for-byte from
`native-offline-bidirectional` at fork commit `3ebf651f`. Keep them separate
from new native settlement captures so changing the EEZL2 predeploy cannot
change the historical commitments. Only the comparison tests use them.
