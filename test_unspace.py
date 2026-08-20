import re
from pypdf import PdfReader

reader = PdfReader(r'c:\Users\Dell\Downloads\857924436-TOMMY-FENECH.pdf')
p3 = reader.pages[3].extract_text()

def unspace_text(text: str) -> str:
    """Detects and fixes PDFs extracted with single-character kerning spaces."""
    tokens = text.split(' ')
    single_letters = sum(1 for t in tokens if len(t.strip('\n\r\t.,!?:;\"\'“”')) == 1)
    ratio = single_letters / max(len(tokens), 1)

    if ratio > 0.3:
        lines = text.split('\n')
        unspaced_lines = []
        for line in lines:
            if not line.strip():
                unspaced_lines.append('')
                continue
            words = re.split(r' {2,}', line)
            cleaned_words = [w.replace(' ', '') for w in words if w.strip()]
            fixed_line = ' '.join(cleaned_words)
            fixed_line = re.sub(r'([.,!?;:])([A-Za-z])', r'\1 \2', fixed_line)
            unspaced_lines.append(fixed_line)
        return '\n'.join(unspaced_lines)
    return text

cleaned = unspace_text(p3)
print('--- UNSPACED REFINED ---')
print(cleaned[:400])
