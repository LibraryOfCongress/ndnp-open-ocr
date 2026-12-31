import os
import sys
import types
import tempfile
from unittest import mock

from PIL import Image

# Provide dummy modules to avoid heavy dependencies during import
segmenter_dummy = types.ModuleType('ndnp_open_ocr.segmenter')
segmenter_dummy.segment_page = lambda x: ([], [])
segmenter_dummy.merge_alto_region_xmls = lambda **kwargs: None
sys.modules['ndnp_open_ocr.segmenter'] = segmenter_dummy
pytesseract_dummy = types.ModuleType('pytesseract')
pytesseract_dummy.get_tesseract_version = lambda: '0.0'
pytesseract_dummy.TesseractError = type('TesseractError', (Exception,), {})
sys.modules['pytesseract'] = pytesseract_dummy

for mod_name in ['exiftool', 'pikepdf', 'cv2']:
    sys.modules.setdefault(mod_name, types.ModuleType(mod_name))

from ndnp_open_ocr.processors import AltoProcessor, OCRProcessor

SAMPLE_ALTO = os.path.join(os.path.dirname(__file__), 'assets', 'sample_alto.xml')


def test_add_description_tags(monkeypatch):
    monkeypatch.setattr('pytesseract.get_tesseract_version', lambda: '5.0')
    processor = AltoProcessor(SAMPLE_ALTO)
    processor.add_description_tags()
    assert processor.soup.find('postProcessingStep') is not None
    software_name = processor.soup.find_all('softwareName')[-1].string
    assert software_name == 'ndnp-open-ocr'


def test_convert_pixels_to_inches():
    processor = AltoProcessor(SAMPLE_ALTO)
    processor.convert_pixels_to_inches((300, 300))
    assert processor.soup.find('MeasurementUnit').string == 'inch1200'
    page = processor.soup.find('Page')
    assert page['WIDTH'] == '1200'
    assert page['HEIGHT'] == '1600'


def test_fix_alto_file_hyphenation():
    with tempfile.NamedTemporaryFile(delete=False, mode='w') as tmp:
        tmp.write(open(SAMPLE_ALTO).read())
    proc = AltoProcessor(tmp.name)
    proc.fix_alto_file_hyphenation()
    strings = proc.soup.find_all('String')
    assert strings[1]['CONTENT'] == 'tal'
    assert strings[1]['SUBS_CONTENT'] == 'tallicd'
    assert strings[1]['SUBS_TYPE'] == 'HypPart1'
    assert strings[2]['CONTENT'] == 'licd'
    assert strings[2]['SUBS_CONTENT'] == 'tallicd'
    assert strings[2]['SUBS_TYPE'] == 'HypPart2'

    # verify final tag ordering and CONTENT values
    lines = proc.soup.find_all('TextLine')
    first_line_children = [c for c in lines[0].children if getattr(c, 'name', None)]
    assert first_line_children[1].name == 'String'
    assert first_line_children[1]['CONTENT'] == 'tal'
    assert first_line_children[2].name == 'HYP'
    assert first_line_children[2]['CONTENT'] == '-'
    assert lines[1].find('String')['CONTENT'] == 'licd'
    os.unlink(tmp.name)


def _write_alto(tmp_path, body, name='alto.xml'):
    alto = tmp_path / name
    alto.write_text(
        '<alto xmlns="http://www.loc.gov/standards/alto/ns-v3#">'
        '<Layout><Page WIDTH="300" HEIGHT="400"><PrintSpace>'
        f'{body}'
        '</PrintSpace></Page></Layout></alto>'
    )
    return str(alto)


def _gap_blocks(tmp_path, full, composite=''):
    image = tmp_path / 'page.png'
    Image.new('1', (300, 400)).save(image)
    proc = AltoProcessor(_write_alto(tmp_path, composite))
    proc.fill_gaps(_write_alto(tmp_path, f'<TextBlock>{full}</TextBlock>', 'full.xml'), image)
    return proc.soup.find('PrintSpace').find_all('TextBlock', recursive=False)


def _line(word, x, y):
    return (
        f'<TextLine><String CONTENT="{word}" HPOS="{x}" VPOS="{y}" '
        'WIDTH="30" HEIGHT="20" WC="0.95"/></TextLine>'
    )


def test_fill_gaps_groups_nearby_lines_without_spanning_the_column(tmp_path):
    blocks = _gap_blocks(tmp_path, (
        _line('first', 10, 20)
        + _line('right', 180, 20)
        + _line('second', 12, 45)
        + _line('last', 10, 350)
    ))

    # Keep column and line order, including when another column intervenes.
    assert [[s['CONTENT'] for s in b.find_all('String')] for b in blocks] == [
        ['first', 'second'], ['last'], ['right']
    ]
    assert [(b['VPOS'], b['HEIGHT']) for b in blocks] == [
        ('20', '45'), ('350', '20'), ('20', '20')
    ]
    assert all(s['WC'] == '0.95' for b in blocks for s in b.find_all('String'))


def test_fill_gaps_does_not_bridge_an_existing_textblock(tmp_path):
    composite = (
        '<ComposedBlock><TextBlock HPOS="10" VPOS="40" WIDTH="30" HEIGHT="18">'
        '<TextLine><String CONTENT="body" HPOS="10" VPOS="43" WIDTH="30" HEIGHT="12"/>'
        '</TextLine></TextBlock></ComposedBlock>'
    )
    blocks = _gap_blocks(tmp_path, _line('top', 10, 20) + _line('bottom', 10, 58), composite)
    assert [(b['VPOS'], b['HEIGHT']) for b in blocks] == [('20', '20'), ('58', '20')]


def test_fill_gaps_separates_disjoint_lines_in_the_same_column_bucket(tmp_path):
    blocks = _gap_blocks(tmp_path, _line('left', 10, 20) + _line('right', 60, 45))
    assert [(b['HPOS'], b['WIDTH']) for b in blocks] == [('10', '30'), ('60', '30')]


def test_fill_gaps_rejoins_overlapping_runs_in_reading_order(tmp_path):
    blocks = _gap_blocks(tmp_path, (
        _line('first', 10, 20)
        + _line('side', 60, 15)
        + _line('below', 10, 65)
        + _line('revisit', 60, 20)
        + _line('last', 10, 350)
    ))

    # Revisiting 'side' also puts 'first' inside the combined bounds.
    assert [[s['CONTENT'] for s in b.find_all('String')] for b in blocks] == [
        ['first', 'side', 'below', 'revisit'], ['last']
    ]
    assert [(b['VPOS'], b['HEIGHT']) for b in blocks] == [('15', '70'), ('350', '20')]


def test_sanitize_string_content(tmp_path):
    body = (
        '<TextBlock><TextLine>'
        '<String CONTENT=" oisalce"/>'
        '<String CONTENT="fine"/>'
        '<SP WIDTH="10"/>'
        '<String CONTENT="ta l" SUBS_CONTENT=" tal licd"/>'
        '<SP WIDTH="10"/>'
        '<String CONTENT="  "/>'
        '</TextLine></TextBlock>'
        '<ComposedBlock><TextBlock><TextLine>'
        '<String CONTENT=" "/>'
        '</TextLine></TextBlock></ComposedBlock>'
    )
    proc = AltoProcessor(_write_alto(tmp_path, body))
    proc.sanitize_string_content()

    strings = proc.soup.find_all('String')
    assert [s['CONTENT'] for s in strings] == ['oisalce', 'fine', 'tal']
    assert strings[2]['SUBS_CONTENT'] == 'tallicd'
    # SP kept between survivors, orphaned SP dropped
    assert len(proc.soup.find_all('SP')) == 1
    # emptied line/block/composed block all removed
    assert len(proc.soup.find_all('TextLine')) == 1
    assert len(proc.soup.find_all('TextBlock')) == 1
    assert len(proc.soup.find_all('ComposedBlock')) == 0


def test_remove_invalid_graphical_elements(tmp_path):
    body = (
        '<Illustration ID="zero_w" WIDTH="0" HEIGHT="1456"/>'
        '<Illustration ID="zero_h" WIDTH="100" HEIGHT="0"/>'
        '<Illustration ID="ok" WIDTH="100" HEIGHT="200"/>'
        '<GraphicalElement ID="no_dims"/>'
    )
    proc = AltoProcessor(_write_alto(tmp_path, body))
    proc.remove_invalid_graphical_elements()

    assert [el['ID'] for el in proc.soup.find_all('Illustration')] == ['ok']
    assert proc.soup.find_all('GraphicalElement') == []


def test_get_postprocessed_pdf_path(tmp_path):
    tiff = tmp_path / 'file.tif'
    tiff.write_bytes(b'')
    processor = OCRProcessor(str(tiff), str(tmp_path))
    expected = tmp_path / 'file.pdf'
    assert processor.get_postprocessed_pdf_path() == str(expected)
