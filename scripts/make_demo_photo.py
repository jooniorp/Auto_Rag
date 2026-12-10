"""가상 종이 서류 사진(카톡으로 받은 사진 가정) 만들기. 데모용, 모든 내용은 지어낸 것."""
import random, sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter

out = sys.argv[1]
W, H = 1240, 1650
paper = Image.new("RGB", (W, H), (250, 248, 240))
d = ImageDraw.Draw(paper)
F = "C:/Windows/Fonts/malgun.ttf"; FB = "C:/Windows/Fonts/malgunbd.ttf"
f_t = ImageFont.truetype(FB, 54); f_b = ImageFont.truetype(F, 34); f_s = ImageFont.truetype(F, 28); f_bb = ImageFont.truetype(FB, 36)
y = 90
d.text((W/2, y), "※ 해커톤 데모용 가상 문서 · 실제 기관 발급 아님", font=f_s, fill=(160, 40, 40), anchor="mm"); y += 90
d.text((W/2, y), "노인맞춤돌봄서비스 신청 접수증", font=f_t, fill=(20, 20, 20), anchor="mm"); y += 60
d.text((W/2, y), "(가상)", font=f_b, fill=(60, 60, 60), anchor="mm"); y += 80
d.line((100, y, W-100, y), fill=(40, 40, 40), width=3); y += 40
rows = [("신 청 인", "이순옥 (가상) · 1949년생"),
        ("주    소", "서울특별시 중구 (상세 주소 생략)"),
        ("신청 구분", "퇴원 후 돌봄 (퇴원일 2026. 12. 5.)"),
        ("접 수 일", "2026. 12. 8."),
        ("대리 신청", "자녀 (가족 대리 신청)"),
        ("상담 예정", "2026. 12. 11. (목) 오전, 담당 생활지원사 방문"),]
for k, v in rows:
    d.text((130, y), k, font=f_bb, fill=(30, 30, 30)); d.text((390, y), v, font=f_b, fill=(30, 30, 30)); y += 70
y += 20; d.line((100, y, W-100, y), fill=(40, 40, 40), width=2); y += 40
notes = ["[안내 사항]",
         "1. 상담 때 퇴원 안내문(또는 진단서)과 신분증을 준비해 주세요.",
         "2. 서비스 제공 여부와 내용은 상담과 조사 후 결정됩니다.",
         "3. 장기요양등급을 받으시면 이 서비스와 함께 받을 수 없습니다.",
         "4. 상담 일정 변경: ○○동 주민센터 복지팀 (가상 02-000-0000)"]
for n in notes:
    d.text((130, y), n, font=f_s if n[0] != "[" else f_bb, fill=(40, 40, 40)); y += 58
y += 60
d.text((W-130, y), "서울특별시 중구 ○○동 주민센터장 (가상)", font=f_bb, fill=(30, 30, 30), anchor="ra")
d.ellipse((W-300, y+50, W-160, y+190), outline=(190, 40, 40), width=6)
d.text((W-230, y+120), "가상", font=f_bb, fill=(190, 40, 40), anchor="mm")
# 휴대폰으로 찍은 느낌: 살짝 회전, 그림자 배경, 약한 흐림
bg = Image.new("RGB", (W+260, H+260), (118, 104, 92))
rot = paper.rotate(-2.2, expand=True, fillcolor=(118, 104, 92))
bg.paste(rot, (110, 100))
bg = bg.filter(ImageFilter.GaussianBlur(0.8)).resize(((W+260)*3//4, (H+260)*3//4))
bg.save(out, quality=82)
print(out, bg.size)
