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
CMD_PANEL_STATE = 0x68  # Panel state broadcast

# Default addresses
ADDR_BOILER = 1
ADDR_MIXER = 32
ADDR_PANEL = 100  # Touch panel address
ADDR_BROADCAST = 0xFFFF
ADDR_PI = 200  # Our address — must differ from any real panel

# HP control scan IDs
SCAN_ID_HP_START = 161       # DWORD: 1=start, 0=clear
SCAN_ID_ECO_MODE = 1060      # WORD: 0x0000=off, 0x4000=on-1, 0xC000=on-2
SCAN_ID_CIRCUIT_1 = 403      # DWORD: 1=enable, 0=disable
SCAN_ID_CIRCUIT_2 = 404      # DWORD: 1=enable, 0=disable
SCAN_ID_CIRCUIT_3 = 405      # DWORD: 1=enable, 0=disable (usually 0)
SCAN_ID_CIRCUIT_4 = 406      # DWORD: 1=enable, 0=disable (usually 0)

# Default panel auth
PANEL_AUTH_USER = "USER-000"
PANEL_AUTH_PASS = "4095"

# Default panel 0x68 state frame
PANEL_STATE_DEFAULT = bytes([35, 0, 0, 0, 1, 1, 0, 1, 1, 0, 7, 47, 17, 27, 3, 234, 7, 5, 86, 0])

# Eco mode values
ECO_OFF = 0x0000
ECO_ON_1 = 0x4000
ECO_ON_2 = 0xC000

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
