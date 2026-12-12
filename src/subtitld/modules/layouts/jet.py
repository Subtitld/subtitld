"""A reader for Jet 4 databases (Microsoft Access 2000's .mdb), as far as a
subtitle tool's project kept in one needs: the tables, and the rows of one
with their numbers, texts and memos. CANVASs' SSTG1 projects (.sdb) are
such databases (modules.layouts.binary).

Followed from Subtitle Edit's JetDatabaseReader (MIT), itself after the
layout mdbtools documents (HACKING in its source):

- the file is pages of 4096 bytes; page 0 is the header, whose bytes from
  0x18 are RC4-scrambled with a fixed key and hold the database key (not
  0 when the pages are encrypted, which is not read here);
- page 2 defines the catalog, MSysObjects, whose rows name each table and
  the page its definition starts on;
- a table definition (pages of type 2, chained) lists the columns: type,
  number, whether it is fixed and where, its size, then the names; and
  points at a usage map, the pages holding its rows;
- a data page (type 1) has a row count at 0x0C and the rows' offsets
  after it, filled from the end of the page; a row ends with its null
  mask, the variable columns' offsets before it; flags 0xC000 on an
  offset mark a deleted row or one moved elsewhere;
- a memo is inline, on one other page ("long value", a row pointer) or a
  chain of them; text is UTF-16, or "compressed" (FF FE, then bytes of
  one character each until a 0 switches to two bytes a character).
"""
import struct

PAGE_SIZE = 4096
_OFFSET_MASK = 0x1FFF
_ROW_COUNT = 0x0C
_MAX_PAGES = 4096
_DATA_PAGE = 0x01
_TABLE_PAGE = 0x02
_CATALOG_PAGE = 2
_HEADER_KEY = bytes((0xC7, 0xDA, 0x39, 0x6B))

BOOL, BYTE, INT, LONG, FLOAT, DOUBLE, TEXT, MEMO = 1, 2, 3, 4, 6, 7, 10, 12


def is_jet4(data):
    return len(data) >= PAGE_SIZE * 3 and data[0] == 0 and data[1] == 1 and data[0x14] == 1


def _u16(buffer, offset):
    return buffer[offset] | (buffer[offset + 1] << 8)


def _u32(buffer, offset):
    return struct.unpack_from('<I', buffer, offset)[0]


def _rc4(key, data):
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) & 0xFF
        state[i], state[j] = state[j], state[i]
    out = bytearray(data)
    x = y = 0
    for k in range(len(out)):
        x = (x + 1) & 0xFF
        y = (y + state[x]) & 0xFF
        state[x], state[y] = state[y], state[x]
        out[k] ^= state[(state[x] + state[y]) & 0xFF]
    return bytes(out)


def decode_text(buffer, start, length):
    """A text column's bytes as text: UTF-16, or Jet's compressed form."""
    if length <= 0 or start < 0 or start + length > len(buffer):
        return ''
    if length >= 2 and buffer[start] == 0xFF and buffer[start + 1] == 0xFE:
        expanded = bytearray()
        compressed = True
        index, end = start + 2, start + length
        while index < end:
            byte = buffer[index]
            if byte == 0:
                compressed = not compressed
                index += 1
            elif compressed:
                expanded += bytes((byte, 0))
                index += 1
            elif index + 1 < end:
                expanded += buffer[index:index + 2]
                index += 2
            else:
                break
        return bytes(expanded).decode('utf-16-le', 'replace')
    return bytes(buffer[start:start + length - length % 2]).decode('utf-16-le', 'replace')


class Database:
    """A Jet 4 database's tables and rows. Raises ValueError for a file
    that is not one."""

    def __init__(self, data):
        if not is_jet4(data):
            raise ValueError('not a Jet 4 database')
        self.data = bytes(data)
        self.page_count = len(data) // PAGE_SIZE
        header = _rc4(_HEADER_KEY, self.data[0x18:0x18 + 128])
        self.key = _u32(header, 0x3E - 0x18)
        self._tables = None

    @property
    def encrypted(self):
        return self.key != 0

    def _page(self, number):
        if number < 0 or number >= self.page_count:
            return None
        return self.data[number * PAGE_SIZE:(number + 1) * PAGE_SIZE]

    def tables(self):
        """{name in lower case: its definition's page}, the user's tables only."""
        if self._tables is None:
            tables = {}
            catalog = self._definition(_CATALOG_PAGE)
            for row in self._rows(catalog):
                kind, number, name = row.get('type'), row.get('id'), row.get('name')
                if not isinstance(kind, int) or not isinstance(number, int) or not isinstance(name, str):
                    continue
                flags = row.get('flags') if isinstance(row.get('flags'), int) else 0
                if kind & 0x7F == 1 and flags & 0x80000002 == 0 and name:
                    tables[name.lower()] = number & 0x00FFFFFF
            self._tables = tables
        return self._tables

    def has_table(self, name):
        return name.lower() in self.tables()

    def read_table(self, name):
        """The rows of table `name`: [{column name in lower case: value}]."""
        page = self.tables().get(name.lower())
        return self._rows(self._definition(page)) if page is not None else []

    def _definition(self, number):
        first = self._page(number)
        if first is None or first[0] != _TABLE_PAGE:
            return None
        stream = bytearray(first)
        visited = {number}
        following = _u32(first, 4)
        while following and following not in visited and len(visited) < _MAX_PAGES:
            visited.add(following)
            page = self._page(following)
            if page is None:
                break
            stream += page[8:]
            following = _u32(page, 4)
        buffer = bytes(stream)
        table = {'page': number, 'variable_count': _u16(buffer, 43), 'usage': _u32(buffer, 55), 'columns': []}
        count = _u16(buffer, 45)
        position = 63 + _u32(buffer, 51) * 12
        for _ in range(count):
            if position + 25 > len(buffer):
                return None
            kind = buffer[position]
            table['columns'].append({'type': kind, 'number': buffer[position + 5],
                                     'variable_number': _u16(buffer, position + 7),
                                     'fixed': bool(buffer[position + 15] & 0x01),
                                     'fixed_offset': _u16(buffer, position + 21),
                                     'size': 0 if kind == BOOL else _u16(buffer, position + 23)})
            position += 25
        for column in table['columns']:
            if position + 2 > len(buffer):
                return None
            length = _u16(buffer, position)
            position += 2
            if position + length > len(buffer):
                return None
            column['name'] = decode_text(buffer, position, length).lower()
            position += length
        table['columns'].sort(key=lambda column: column['number'])
        return table

    def _usage_pages(self, pointer):
        found = self._find_row(pointer)
        if not found or found[2] < 1:
            return []
        buffer, start, length = found
        pages = []
        if buffer[start] == 0:
            if length < 5:
                return []
            base = _u32(buffer, start + 1)
            for bit in range((length - 5) * 8):
                if buffer[start + 5 + bit // 8] & (1 << (bit % 8)):
                    pages.append(base + bit)
        elif buffer[start] == 1:
            per_page = (PAGE_SIZE - 4) * 8
            for map_index in range((length - 1) // 4):
                map_page = self._page(_u32(buffer, start + 1 + map_index * 4) or -1)
                if map_page is None:
                    continue
                for bit in range(per_page):
                    if map_page[4 + bit // 8] & (1 << (bit % 8)):
                        pages.append(map_index * per_page + bit)
        return pages

    def _rows(self, table):
        rows = []
        if table is None:
            return rows
        for number in self._usage_pages(table['usage']):
            page = self._page(number)
            if page is None or page[0] != _DATA_PAGE or _u32(page, 4) != table['page']:
                continue
            for index in range(_u16(page, _ROW_COUNT)):
                found = _row_on_page(page, index)
                if not found or not found[2] or found[0] & 0xC000:
                    continue
                row = self._crack(table, page, found[1], found[2])
                if row is not None:
                    rows.append(row)
        return rows

    def _find_row(self, pointer):
        page = self._page(pointer >> 8)
        if page is None:
            return None
        found = _row_on_page(page, pointer & 0xFF)
        return (page, found[1], found[2]) if found else None

    def _crack(self, table, page, start, length):
        end = start + length - 1
        column_count = _u16(page, start)
        mask_size = (column_count + 7) // 8
        if mask_size + 1 >= length:
            return None
        mask_start = end - mask_size + 1
        variable_count = 0
        offsets = None
        if table['variable_count'] > 0:
            if mask_size + 3 > length:
                return None
            variable_count = _u16(page, end - mask_size - 1)
            if mask_size + 3 + variable_count * 2 + 2 > length:
                return None
            offsets = [_u16(page, end - mask_size - 3 - i * 2) for i in range(variable_count + 1)]
        fixed_count = column_count - variable_count
        fixed_found = 0
        row = {}
        for column in table['columns']:
            mask_byte = column['number'] // 8
            present = mask_byte < mask_size and bool(page[mask_start + mask_byte] & (1 << (column['number'] % 8)))
            if column['type'] == BOOL:
                row[column['name']] = present      # a boolean is its bit in the null mask
                continue
            if column['fixed'] and fixed_found < fixed_count:
                value_start, size = start + 2 + column['fixed_offset'], column['size']
                fixed_found += 1
            elif not column['fixed'] and offsets is not None and column['variable_number'] < variable_count:
                value_start = start + offsets[column['variable_number']]
                size = offsets[column['variable_number'] + 1] - offsets[column['variable_number']]
            else:
                present, value_start, size = False, 0, 0
            if not present or size < 0 or value_start + size > start + length:
                row[column['name']] = None
                continue
            row[column['name']] = self._value(column['type'], page, value_start, size)
        return row

    def _value(self, kind, page, start, size):
        if kind == BYTE:
            return page[start] if size >= 1 else None
        if kind == INT:
            return struct.unpack_from('<h', page, start)[0] if size >= 2 else None
        if kind == LONG:
            return struct.unpack_from('<i', page, start)[0] if size >= 4 else None
        if kind == FLOAT:
            return float(struct.unpack_from('<f', page, start)[0]) if size >= 4 else None
        if kind == DOUBLE:
            return struct.unpack_from('<d', page, start)[0] if size >= 8 else None
        if kind == TEXT:
            return decode_text(page, start, size)
        if kind == MEMO:
            return self._memo(page, start, size)
        return bytes(page[start:start + size])

    def _memo(self, page, start, size):
        if size < 12:
            return ''
        length_flags, pointer = _u32(page, start), _u32(page, start + 4)
        if length_flags & 0x80000000:
            return decode_text(page, start + 12, size - 12)
        if length_flags & 0x40000000:
            found = self._find_row(pointer)
            return decode_text(*found) if found else ''
        if length_flags & 0xFF000000:
            return ''
        total = length_flags & 0x00FFFFFF
        chunks = bytearray()
        visited = set()
        while pointer and pointer not in visited and len(visited) < _MAX_PAGES:
            visited.add(pointer)
            found = self._find_row(pointer)
            if not found or found[2] < 4:
                break
            value_page, value_start, value_length = found
            if len(chunks) + value_length - 4 > total:
                break
            chunks += value_page[value_start + 4:value_start + value_length]
            pointer = _u32(value_page, value_start)
        return decode_text(bytes(chunks), 0, len(chunks))


def _row_on_page(page, index):
    """(flags, start, length) of row `index` on a data page, else None."""
    slot = _ROW_COUNT + 2 + index * 2
    if index < 0 or slot + 2 > PAGE_SIZE:
        return None
    raw = _u16(page, slot)
    flags, start = raw & ~_OFFSET_MASK, raw & _OFFSET_MASK
    end = PAGE_SIZE if index == 0 else _u16(page, slot - 2) & _OFFSET_MASK
    if start >= PAGE_SIZE or start > end or end > PAGE_SIZE:
        return None
    return flags, start, end - start
