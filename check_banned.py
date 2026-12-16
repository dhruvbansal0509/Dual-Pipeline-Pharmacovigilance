import re, sys

banned = [
    'Disprov', 'prove', '100.0%', 'near-zero', 'ahead of FAERS',
    'earlier than spontaneous', 'Live Surveillance', '23.7M cases',
    'patients do not report', 'distinct reviewer', 'distinct patients'
]

files = [
    'Handoffs/DDA3_Handoff_5.md',
    'Handoffs/Gem_3.8_Flash_High_Handoff_2.md',
    'Code/FAERSoutput/dashboard.html',
    'README.md'
]

import pptx

prs = pptx.Presentation('Final_Presentation_Dual_Pipeline.pptx')
pptx_text = []
for slide in prs.slides:
    for shape in slide.shapes:
        if shape.has_text_frame:
            for p in shape.text_frame.paragraphs:
                pptx_text.append(p.text)
        if shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    pptx_text.append(cell.text)
pptx_content = ' '.join(pptx_text)

total_hits = 0
for filepath in files:
    with open(filepath, 'r', encoding='utf-8') as f:
        text = f.read()

    print(f"Auditing {filepath}...")
    file_hits = 0
    for b in banned:
        # Avoid false positives on 'provenance' when searching for 'prove'
        if b.lower() == 'prove':
            matches = re.findall(r'\b(proven|proved|proves|proving)\b', text, re.IGNORECASE)
        else:
            matches = re.findall(re.escape(b), text, re.IGNORECASE)
        if matches:
            print(f"  HIT '{b}': {len(matches)} matches")
            file_hits += len(matches)

    # Check standalone 4.75 and 5.88 (excluding decimals like 754.75)
    m475 = re.findall(r'(?<!\d)4\.75(?!\d)', text)
    if m475:
        print(f"  HIT standalone '4.75': {len(m475)} matches")
        file_hits += len(m475)

    m588 = re.findall(r'(?<!\d)5\.88(?!\d)', text)
    if m588:
        print(f"  HIT standalone '5.88': {len(m588)} matches")
        file_hits += len(m588)

    print(f"Hits in {filepath}: {file_hits}\n")
    total_hits += file_hits

print("Auditing Final_Presentation_Dual_Pipeline.pptx...")
pptx_hits = 0
for b in banned:
    if b.lower() == 'prove':
        matches = re.findall(r'\b(proven|proved|proves|proving)\b', pptx_content, re.IGNORECASE)
    else:
        matches = re.findall(re.escape(b), pptx_content, re.IGNORECASE)
    if matches:
        print(f"  HIT '{b}': {len(matches)} matches")
        pptx_hits += len(matches)

m475 = re.findall(r'(?<!\d)4\.75(?!\d)', pptx_content)
if m475:
    print(f"  HIT standalone '4.75': {len(m475)} matches")
    pptx_hits += len(m475)

m588 = re.findall(r'(?<!\d)5\.88(?!\d)', pptx_content)
if m588:
    print(f"  HIT standalone '5.88': {len(m588)} matches")
    pptx_hits += len(m588)

print(f"Hits in Final_Presentation_Dual_Pipeline.pptx: {pptx_hits}\n")
total_hits += pptx_hits

print(f"Grand Total Banned Hits: {total_hits}")
sys.exit(total_hits)
