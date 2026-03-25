"""GM3 protocol constants for CMCU (Centrometal Control Unit) controllers."""

# Frame delimiters
FRAME_START = 0x68
FRAME_STOP = 0x16

# Command codes
CMD_SCAN = 0x01
CMD_READ = 0x02
CMD_PING = 0x09
CMD_WRITE_FORCE = 0x29
CMD_READ_VAL = 0x43
CMD_WRITE_VAL = 0x44
CMD_WRITE_VAL_V3 = 0x45

# Response codes (command | 0x80)
RESP_SCAN = 0x81
RESP_READ = 0x82
RESP_PING = 0x89
RESP_READ_VAL = 0xC3

# Broadcast frame commands
CMD_BROADCAST_HEADER = 0x40
CMD_BROADCAST_DATA = 0xC0

# Default addresses
ADDR_BOILER = 1
ADDR_MIXER = 32
ADDR_PANEL = 0
ADDR_THERMOSTAT = 100
ADDR_PI = 200  # Our address — must differ from any real panel

# Data type IDs
TYPE_SHORT_INT = 1   # signed byte
TYPE_INT = 2         # signed 16-bit
TYPE_LONG_INT = 3    # signed 32-bit
TYPE_BYTE = 4        # unsigned byte
TYPE_WORD = 5        # unsigned 16-bit
TYPE_DWORD = 6       # unsigned 32-bit
TYPE_FLOAT = 7       # IEEE 754 float
TYPE_LONG_REAL = 9   # 64-bit double
TYPE_BOOLEAN = 10    # unsigned byte
TYPE_STRING = 12     # null-terminated

TYPE_MAP = {
    1: ("SHORT_INT", "<b", 1),
    2: ("INT", "<h", 2),
    3: ("LONG_INT", "<i", 4),
    4: ("BYTE", "<B", 1),
    5: ("WORD", "<H", 2),
    6: ("DWORD", "<I", 4),
    7: ("FLOAT", "<f", 4),
    9: ("LONG_REAL", "<d", 8),
    10: ("BOOLEAN", "<B", 1),
    12: ("STRING", None, None),
}
