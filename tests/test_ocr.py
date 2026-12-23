from apc.parse.ocr import parse_tesseract_tsv


def test_tesseract_tsv_is_converted_to_points():
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "1\t1\t0\t0\t0\t0\t0\t0\t2480\t3508\t-1\t\n"
        "5\t1\t1\t1\t1\t1\t300\t600\t150\t50\t96.5\tRevenue\n"
        "5\t1\t1\t1\t1\t2\t500\t600\t100\t50\t-1\t \n"
    )
    [w] = parse_tesseract_tsv(tsv, dpi=300)
    assert w.text == "Revenue" and w.conf == 96.5
    assert (w.x0, w.top, w.x1, w.bottom) == (72.0, 144.0, 108.0, 156.0)
