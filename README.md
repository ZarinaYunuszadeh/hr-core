# HR yadro (ishchi nom)

Ko‘p mijozli HR tizimining yadrosi: kompaniya, tuzilma, shtat jadvali, xodim, kadr hujjatlari, rollar, o‘zgarishlar jurnali.

## Ishga tushirish
    pip install -r requirements.txt
    python manage.py migrate
    python manage.py seed_demo --password <parol>
    python manage.py runserver

## Qoidalar
- Har bir yozuv bitta kompaniyaga tegishli; so‘rovlar faqat `core/scope.py` orqali o‘tadi.
- Xodim lavozimi qo‘lda o‘zgarmaydi: faqat `HRDocument.post()` orqali.
- `python manage.py test` har o‘zgarishdan keyin o‘tishi shart.
