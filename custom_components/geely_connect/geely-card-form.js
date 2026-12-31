/* The form for a card's options in Home Assistant's card editor.
 *
 * geely-card.js asks for this file the first time one of its cards is opened
 * for editing; a dashboard that is only looked at never loads it. The fields
 * are Home Assistant's own (ha-form). Here is which of them each card has,
 * what they say, and what holds while an option is not set: the form shows
 * that, and writes into the card's YAML only what an owner changes. What it
 * does not know stays there as it is. */
"use strict";

(() => {
  /* ---------------------------------------------------------- words ----- */
  /* The form's own words, beside the ones it takes from the cards; every
   * language has every key, as in geely-card.js. */
  const WORDS = {
    en: {
      "form.auto": "Automatic",
      "form.by_country": "Automatic: by the country set in Home Assistant",
      "form.by_name": "Automatic: by the car's name",
      "form.group.looks": "Appearance",
      "form.group.buttons": "Buttons and links",
      "form.group.battery": "Battery and charging",
      "form.group.commands": "Commands",
      "form.prefix": "Car",
      "form.name": "Title",
      "form.name.help": "Empty: the car's name",
      "form.hide_name": "Hide the title",
      "form.language": "Language",
      "form.language.auto": "As in the profile",
      "form.paint": "Paint color",
      "form.color": "Color name or code",
      "form.color.help": "Such as darkred or #2f5f8f. Empty: silver",
      "form.transparent": "No background",
      "form.car_image": "Photo of the car",
      "form.car_image.help": "Its address, such as /local/geely/mycar.png",
      "form.car_image_facing": "Direction of the car in the photo",
      "form.car_image_facing.left": "To the left",
      "form.car_image_facing.right": "To the right",
      "form.rhd": "Steering wheel",
      "form.rhd.false": "On the left",
      "form.rhd.true": "On the right",
      "form.boot": "What the trunk is called",
      "form.charge_port": "Charge port",
      "form.charge_port.fl": "Front left",
      "form.charge_port.fr": "Front right",
      "form.charge_port.rl": "Rear left",
      "form.charge_port.rr": "Rear right",
      "form.animations": "Animations",
      "form.tire_low": "Low pressure warning below",
      "form.tire_flat": "Puncture warning below",
      "form.tire.help": "0: no warning",
      "form.buttons": "Buttons",
      "form.buttons.help": "In this order",
      "form.buttons.six": "Empty: the usual six",
      "form.hide": "Hide",
      "form.hide.header": "Everything above the car",
      "form.hide.details": "Everything below the car",
      "form.nav": "Map links",
      "form.nav_mode": "Map links show",
      "form.nav_mode.navigate": "Route to the car",
      "form.nav_mode.locate": "Location of the car",
      "form.nav_travel": "Travel mode",
      "form.nav_travel.walking": "Walking",
      "form.nav_travel.driving": "Driving",
      "form.nav_travel.transit": "Public transport",
      "form.nav_travel.bicycling": "Cycling",
      "form.battery_size": "Size of the battery level",
      "form.battery_size.help": "0: small, in the corner",
      "form.battery_bold": "Battery level in bold",
      "form.show_parked": "Show that the car is parked",
      "form.charging_countdown": "Countdown while charging",
      "form.cooldown": "Pause after each command",
      "form.cooldown.help": "The car carries out one at a time",
      "form.driving_lock": "Lock the buttons while driving",
      "form.charger": "Home charger",
      "form.charger.help": "Automatic finds one charging station. Off hides it",
      "form.charger_switch": "Charger start/stop switch",
      "form.charger_start": "Charger start button",
      "form.charger_stop": "Charger stop button",
      "form.charger_status": "Charger status",
      "form.charger_power": "Charger power",
      "form.charger_energy": "Charger session energy",
      "form.charger_current": "Charger current",
    },
    th: {
      "form.auto": "อัตโนมัติ",
      "form.by_country": "อัตโนมัติ: ตามประเทศที่ตั้งไว้ใน Home Assistant",
      "form.by_name": "อัตโนมัติ: ตามชื่อรถ",
      "form.group.looks": "รูปลักษณ์",
      "form.group.buttons": "ปุ่มและลิงก์",
      "form.group.battery": "แบตเตอรี่และการชาร์จ",
      "form.group.commands": "คำสั่ง",
      "form.prefix": "รถ",
      "form.name": "ชื่อบนการ์ด",
      "form.name.help": "หากเว้นว่างไว้ จะใช้ชื่อรถ",
      "form.hide_name": "ซ่อนชื่อบนการ์ด",
      "form.language": "ภาษา",
      "form.language.auto": "ตามโปรไฟล์ผู้ใช้",
      "form.paint": "สีตัวรถ",
      "form.color": "ชื่อสีหรือรหัสสี",
      "form.color.help": "เช่น darkred หรือ #2f5f8f หากเว้นว่างไว้ จะเป็นสีเงิน",
      "form.transparent": "ไม่มีพื้นหลัง",
      "form.car_image": "รูปถ่ายรถ",
      "form.car_image.help": "ที่อยู่ไฟล์รูป เช่น /local/geely/mycar.png",
      "form.car_image_facing": "ทิศทางของรถในรูป",
      "form.car_image_facing.left": "หันไปทางซ้าย",
      "form.car_image_facing.right": "หันไปทางขวา",
      "form.rhd": "ตำแหน่งพวงมาลัย",
      "form.rhd.false": "ด้านซ้าย",
      "form.rhd.true": "ด้านขวา",
      "form.boot": "คำเรียกที่เก็บของท้ายรถ",
      "form.charge_port": "ช่องชาร์จ",
      "form.charge_port.fl": "ด้านหน้าซ้าย",
      "form.charge_port.fr": "ด้านหน้าขวา",
      "form.charge_port.rl": "ด้านหลังซ้าย",
      "form.charge_port.rr": "ด้านหลังขวา",
      "form.animations": "ภาพเคลื่อนไหว",
      "form.tire_low": "เตือนลมยางต่ำเมื่อต่ำกว่า",
      "form.tire_flat": "เตือนยางรั่วเมื่อลมยางต่ำกว่า",
      "form.tire.help": "0: ไม่เตือน",
      "form.buttons": "ปุ่ม",
      "form.buttons.help": "แสดงตามลำดับนี้",
      "form.buttons.six": "หากเว้นว่างไว้ จะแสดงปุ่มมาตรฐาน 6 ปุ่ม",
      "form.hide": "ซ่อน",
      "form.hide.header": "ทุกอย่างที่อยู่เหนือรูปรถ",
      "form.hide.details": "ทุกอย่างที่อยู่ใต้รูปรถ",
      "form.nav": "ลิงก์แผนที่",
      "form.nav_mode": "สิ่งที่ลิงก์แผนที่แสดง",
      "form.nav_mode.navigate": "เส้นทางไปยังรถ",
      "form.nav_mode.locate": "ตำแหน่งของรถ",
      "form.nav_travel": "วิธีการเดินทาง",
      "form.nav_travel.walking": "เดินเท้า",
      "form.nav_travel.driving": "ขับรถ",
      "form.nav_travel.transit": "ขนส่งสาธารณะ",
      "form.nav_travel.bicycling": "ขี่จักรยาน",
      "form.battery_size": "ขนาดตัวเลขเปอร์เซ็นต์แบตเตอรี่",
      "form.battery_size.help": "0: ขนาดเล็ก ที่มุมการ์ด",
      "form.battery_bold": "แสดงเปอร์เซ็นต์แบตเตอรี่เป็นตัวหนา",
      "form.show_parked": "แสดงว่ารถจอดอยู่",
      "form.charging_countdown": "นับถอยหลังขณะชาร์จ",
      "form.cooldown": "เวลารอหลังแต่ละคำสั่ง",
      "form.cooldown.help": "รถทำตามคำสั่งได้ทีละคำสั่ง",
      "form.driving_lock": "ล็อกปุ่มขณะขับรถ",
      "form.charger": "เครื่องชาร์จที่บ้าน",
      "form.charger.help": "อัตโนมัติจะหาสถานีชาร์จหนึ่งแห่ง ปิดเพื่อซ่อน",
      "form.charger_switch": "สวิตช์เริ่ม/หยุดของเครื่องชาร์จ",
      "form.charger_start": "ปุ่มเริ่มของเครื่องชาร์จ",
      "form.charger_stop": "ปุ่มหยุดของเครื่องชาร์จ",
      "form.charger_status": "สถานะเครื่องชาร์จ",
      "form.charger_power": "กำลังของเครื่องชาร์จ",
      "form.charger_energy": "พลังงานของรอบชาร์จ",
      "form.charger_current": "กระแสของเครื่องชาร์จ",
    },
    it: {
      "form.auto": "Automatico",
      "form.by_country": "Automatico: in base alla nazione impostata in Home Assistant",
      "form.by_name": "Automatico: in base al nome dell'auto",
      "form.group.looks": "Aspetto",
      "form.group.buttons": "Pulsanti e collegamenti",
      "form.group.battery": "Batteria e ricarica",
      "form.group.commands": "Comandi",
      "form.prefix": "Auto",
      "form.name": "Titolo",
      "form.name.help": "Vuoto: nome dell'auto",
      "form.hide_name": "Nascondi il titolo",
      "form.language": "Lingua",
      "form.language.auto": "Come nel profilo utente",
      "form.paint": "Colore della carrozzeria",
      "form.color": "Nome o codice del colore",
      "form.color.help": "Ad esempio darkred o #2f5f8f. Vuoto: argento",
      "form.transparent": "Nessuno sfondo",
      "form.car_image": "Foto dell'auto",
      "form.car_image.help": "Indirizzo della foto, ad esempio /local/geely/mycar.png",
      "form.car_image_facing": "Direzione dell'auto nella foto",
      "form.car_image_facing.left": "Verso sinistra",
      "form.car_image_facing.right": "Verso destra",
      "form.rhd": "Volante",
      "form.rhd.false": "A sinistra",
      "form.rhd.true": "A destra",
      "form.boot": "Nome usato per il bagagliaio",
      "form.charge_port": "Presa di ricarica",
      "form.charge_port.fl": "Anteriore sinistra",
      "form.charge_port.fr": "Anteriore destra",
      "form.charge_port.rl": "Posteriore sinistra",
      "form.charge_port.rr": "Posteriore destra",
      "form.animations": "Animazioni",
      "form.tire_low": "Avviso di bassa pressione sotto",
      "form.tire_flat": "Avviso di foratura sotto",
      "form.tire.help": "0: nessun avviso",
      "form.buttons": "Pulsanti",
      "form.buttons.help": "In questo ordine",
      "form.buttons.six": "Vuoto: i sei pulsanti predefiniti",
      "form.hide": "Nascondi",
      "form.hide.header": "Tutto ciò che è sopra l'auto",
      "form.hide.details": "Tutto ciò che è sotto l'auto",
      "form.nav": "Collegamenti alle mappe",
      "form.nav_mode": "Le mappe mostrano",
      "form.nav_mode.navigate": "Percorso verso l'auto",
      "form.nav_mode.locate": "Posizione dell'auto",
      "form.nav_travel": "Modalità di spostamento",
      "form.nav_travel.walking": "A piedi",
      "form.nav_travel.driving": "In auto",
      "form.nav_travel.transit": "Con i mezzi pubblici",
      "form.nav_travel.bicycling": "In bicicletta",
      "form.battery_size": "Dimensione della percentuale di carica",
      "form.battery_size.help": "0: piccola, nell'angolo",
      "form.battery_bold": "Percentuale di carica in grassetto",
      "form.show_parked": "Mostra lo stato «Parcheggiata»",
      "form.charging_countdown": "Mostra il tempo di ricarica rimanente",
      "form.cooldown": "Pausa dopo ogni comando",
      "form.cooldown.help": "L'auto esegue un comando alla volta",
      "form.driving_lock": "Blocca i pulsanti durante la marcia",
      "form.charger": "Caricatore di casa",
      "form.charger.help": "Automatico trova una stazione di ricarica. Spento la nasconde",
      "form.charger_switch": "Interruttore avvio/stop del caricatore",
      "form.charger_start": "Pulsante di avvio del caricatore",
      "form.charger_stop": "Pulsante di stop del caricatore",
      "form.charger_status": "Stato del caricatore",
      "form.charger_power": "Potenza del caricatore",
      "form.charger_energy": "Energia della sessione",
      "form.charger_current": "Corrente del caricatore",
    },
    bg: {
      "form.auto": "Автоматично",
      "form.by_country": "Автоматично: според държавата, зададена в Home Assistant",
      "form.by_name": "Автоматично: според името на колата",
      "form.group.looks": "Външен вид",
      "form.group.buttons": "Бутони и връзки",
      "form.group.battery": "Батерия и зареждане",
      "form.group.commands": "Команди",
      "form.prefix": "Кола",
      "form.name": "Заглавие",
      "form.name.help": "Ако е празно: името на колата",
      "form.hide_name": "Скриване на заглавието",
      "form.language": "Език",
      "form.language.auto": "Както в потребителския профил",
      "form.paint": "Цвят на колата",
      "form.color": "Име или код на цвета",
      "form.color.help": "Например darkred или #2f5f8f. Ако е празно: сребрист",
      "form.transparent": "Без фон",
      "form.car_image": "Снимка на колата",
      "form.car_image.help": "Адрес на снимката или път до нея, например /local/geely/mycar.png",
      "form.car_image_facing": "Посока на колата на снимката",
      "form.car_image_facing.left": "Наляво",
      "form.car_image_facing.right": "Надясно",
      "form.rhd": "Разположение на волана",
      "form.rhd.false": "Отляво",
      "form.rhd.true": "Отдясно",
      "form.boot": "Как се нарича багажникът",
      "form.charge_port": "Порт за зареждане",
      "form.charge_port.fl": "Отпред вляво",
      "form.charge_port.fr": "Отпред вдясно",
      "form.charge_port.rl": "Отзад вляво",
      "form.charge_port.rr": "Отзад вдясно",
      "form.animations": "Анимации",
      "form.tire_low": "Праг за ниско налягане",
      "form.tire_flat": "Праг за спукана гума",
      "form.tire.help": "0: без предупреждение",
      "form.buttons": "Бутони",
      "form.buttons.help": "Показват се в този ред",
      "form.buttons.six": "Ако е празно: обичайните шест бутона",
      "form.hide": "Скриване",
      "form.hide.header": "Всичко над изображението на колата",
      "form.hide.details": "Всичко под изображението на колата",
      "form.nav": "Приложения за навигация",
      "form.nav_mode": "Приложението за навигация показва",
      "form.nav_mode.navigate": "Маршрут до колата",
      "form.nav_mode.locate": "Местоположение на колата",
      "form.nav_travel": "Начин на придвижване",
      "form.nav_travel.walking": "Пеша",
      "form.nav_travel.driving": "С кола",
      "form.nav_travel.transit": "С обществен транспорт",
      "form.nav_travel.bicycling": "С велосипед",
      "form.battery_size": "Размер на процента на батерията",
      "form.battery_size.help": "0: малък, в ъгъла",
      "form.battery_bold": "Процент на батерията с удебелен шрифт",
      "form.show_parked": "Показване дали колата е паркирана",
      "form.charging_countdown": "Обратно броене при зареждане",
      "form.cooldown": "Пауза след всяка команда",
      "form.cooldown.help": "Колата изпълнява командите една по една",
      "form.driving_lock": "Заключване на бутоните при движение",
      "form.charger": "Домашно зарядно",
      "form.charger.help": "Автоматично намира една зарядна станция. Изключено я скрива",
      "form.charger_switch": "Ключ старт/стоп на зарядното",
      "form.charger_start": "Бутон старт на зарядното",
      "form.charger_stop": "Бутон стоп на зарядното",
      "form.charger_status": "Състояние на зарядното",
      "form.charger_power": "Мощност на зарядното",
      "form.charger_energy": "Енергия за сесията",
      "form.charger_current": "Ток на зарядното",
    },
    pt: {
      "form.auto": "Automático",
      "form.by_country": "Automático: conforme o país definido no Home Assistant",
      "form.by_name": "Automático: conforme o nome do carro",
      "form.group.looks": "Aparência",
      "form.group.buttons": "Botões e links",
      "form.group.battery": "Bateria e carga",
      "form.group.commands": "Comandos",
      "form.prefix": "Carro",
      "form.name": "Título",
      "form.name.help": "Se ficar vazio: o nome do carro",
      "form.hide_name": "Ocultar o título",
      "form.language": "Idioma",
      "form.language.auto": "Conforme o perfil do usuário",
      "form.paint": "Cor do carro",
      "form.color": "Nome ou código da cor",
      "form.color.help": "Por exemplo, darkred ou #2f5f8f. Se ficar vazio: prata",
      "form.transparent": "Sem fundo",
      "form.car_image": "Foto do carro",
      "form.car_image.help": "Endereço ou caminho da foto, por exemplo /local/geely/mycar.png",
      "form.car_image_facing": "Orientação do carro na foto",
      "form.car_image_facing.left": "Para a esquerda",
      "form.car_image_facing.right": "Para a direita",
      "form.rhd": "Posição do volante",
      "form.rhd.false": "Do lado esquerdo",
      "form.rhd.true": "Do lado direito",
      "form.boot": "Nome para o porta-malas",
      "form.charge_port": "Posição da tomada de carga",
      "form.charge_port.fl": "Dianteira esquerda",
      "form.charge_port.fr": "Dianteira direita",
      "form.charge_port.rl": "Traseira esquerda",
      "form.charge_port.rr": "Traseira direita",
      "form.animations": "Animações",
      "form.tire_low": "Limite para aviso de pressão baixa",
      "form.tire_flat": "Limite para aviso de pneu furado",
      "form.tire.help": "0: sem aviso",
      "form.buttons": "Botões",
      "form.buttons.help": "Aparecem nesta ordem",
      "form.buttons.six": "Se ficar vazio: os seis botões habituais",
      "form.hide": "Ocultar",
      "form.hide.header": "Tudo o que aparece acima do carro",
      "form.hide.details": "Tudo o que aparece abaixo do carro",
      "form.nav": "Links para mapas",
      "form.nav_mode": "Os links para mapas mostram",
      "form.nav_mode.navigate": "Rota até o carro",
      "form.nav_mode.locate": "Localização do carro",
      "form.nav_travel": "Meio de transporte",
      "form.nav_travel.walking": "A pé",
      "form.nav_travel.driving": "De carro",
      "form.nav_travel.transit": "De transporte público",
      "form.nav_travel.bicycling": "De bicicleta",
      "form.battery_size": "Tamanho da porcentagem da bateria",
      "form.battery_size.help": "0: pequena, no canto",
      "form.battery_bold": "Porcentagem da bateria em negrito",
      "form.show_parked": "Mostrar se o carro está estacionado",
      "form.charging_countdown": "Contagem regressiva durante a carga",
      "form.cooldown": "Pausa após cada comando",
      "form.cooldown.help": "O carro executa um comando por vez",
      "form.driving_lock": "Bloquear botões com o carro em movimento",
      "form.charger": "Carregador de casa",
      "form.charger.help": "Automático encontra uma estação de carga. Desligado a oculta",
      "form.charger_switch": "Interruptor iniciar/parar do carregador",
      "form.charger_start": "Botão iniciar do carregador",
      "form.charger_stop": "Botão parar do carregador",
      "form.charger_status": "Estado do carregador",
      "form.charger_power": "Potência do carregador",
      "form.charger_energy": "Energia da sessão",
      "form.charger_current": "Corrente do carregador",
    },
    he: {
      "form.auto": "אוטומטי",
      "form.by_country": "אוטומטי: לפי המדינה שמוגדרת ב-Home Assistant",
      "form.by_name": "אוטומטי: לפי שם הרכב",
      "form.group.looks": "מראה",
      "form.group.buttons": "כפתורים וקישורים",
      "form.group.battery": "סוללה וטעינה",
      "form.group.commands": "פקודות",
      "form.prefix": "רכב",
      "form.name": "כותרת",
      "form.name.help": "ריק: שם הרכב",
      "form.hide_name": "הסתרת הכותרת",
      "form.language": "שפה",
      "form.language.auto": "לפי הפרופיל",
      "form.paint": "צבע הרכב",
      "form.color": "שם או קוד של צבע",
      "form.color.help": "למשל darkred או \u2068#2f5f8f\u2069. ריק: כסוף",
      "form.transparent": "בלי רקע",
      "form.car_image": "תמונה של הרכב",
      "form.car_image.help": "כתובת התמונה, למשל \u2068/local/geely/mycar.png\u2069",
      "form.car_image_facing": "כיוון הרכב בתמונה",
      "form.car_image_facing.left": "שמאלה",
      "form.car_image_facing.right": "ימינה",
      "form.rhd": "מיקום ההגה",
      "form.rhd.false": "בצד שמאל",
      "form.rhd.true": "בצד ימין",
      "form.boot": "השם של תא המטען",
      "form.charge_port": "מיקום שקע הטעינה",
      "form.charge_port.fl": "קדמי שמאלי",
      "form.charge_port.fr": "קדמי ימני",
      "form.charge_port.rl": "אחורי שמאלי",
      "form.charge_port.rr": "אחורי ימני",
      "form.animations": "אנימציות",
      "form.tire_low": "סף לאזהרת לחץ נמוך",
      "form.tire_flat": "סף לאזהרת תקר",
      "form.tire.help": "0: בלי אזהרה",
      "form.buttons": "כפתורים",
      "form.buttons.help": "מוצגים לפי הסדר הזה",
      "form.buttons.six": "ריק: ששת הכפתורים הרגילים",
      "form.hide": "הסתרה",
      "form.hide.header": "כל מה שמעל הרכב",
      "form.hide.details": "כל מה שמתחת לרכב",
      "form.nav": "קישורי מפות",
      "form.nav_mode": "קישורי המפות מציגים",
      "form.nav_mode.navigate": "מסלול אל הרכב",
      "form.nav_mode.locate": "מיקום הרכב",
      "form.nav_travel": "אמצעי הגעה",
      "form.nav_travel.walking": "הליכה",
      "form.nav_travel.driving": "נסיעה ברכב",
      "form.nav_travel.transit": "תחבורה ציבורית",
      "form.nav_travel.bicycling": "רכיבה על אופניים",
      "form.battery_size": "גודל אחוז הסוללה",
      "form.battery_size.help": "0: קטן, בפינה",
      "form.battery_bold": "אחוז הסוללה בהדגשה",
      "form.show_parked": "הצגת מצב חניה",
      "form.charging_countdown": "ספירה לאחור בזמן טעינה",
      "form.cooldown": "המתנה אחרי כל פקודה",
      "form.cooldown.help": "הרכב מבצע פקודה אחת בכל פעם",
      "form.driving_lock": "חסימת הכפתורים בזמן נסיעה",
      "form.charger": "עמדת טעינה ביתית",
      "form.charger.help": "אוטומטי מוצא עמדת טעינה אחת. כבוי מסתיר אותה",
      "form.charger_switch": "מתג התחלה/עצירה של העמדה",
      "form.charger_start": "כפתור התחלה של העמדה",
      "form.charger_stop": "כפתור עצירה של העמדה",
      "form.charger_status": "מצב עמדת הטעינה",
      "form.charger_power": "הספק עמדת הטעינה",
      "form.charger_energy": "אנרגיית הטעינה הנוכחית",
      "form.charger_current": "זרם עמדת הטעינה",
    },
  };

  /* -------------------------------------------------------- options ----- */
  /* What holds while an option is not set. */
  const UNSET = {
    hide_name: false, language: "auto", transparent: false, animations: true, boot: "auto", rhd: "auto",
    charge_port: "auto", car_image_facing: "left", tire_low: 190, tire_flat: 100,
    nav: ["maps", "waze"], nav_mode: "navigate", nav_travel: "auto", hide: [], buttons: [],
    battery_size: 0, battery_bold: true, show_parked: false, charging_countdown: false,
    charge_time_format: "min", cooldown: 3, driving_lock: true, paint: [143, 153, 164],
    charger: true, charger_switch: "", charger_start: "", charger_stop: "",
    charger_status: "", charger_power: "", charger_energy: "", charger_current: "",
  };
  const CHARGER_FIELDS = ["charger_switch", "charger_start", "charger_stop",
    "charger_status", "charger_power", "charger_energy", "charger_current"];
  const CHARGER_FORM = ["charger", "charger_switch", "charger_start", "charger_stop",
    "charger_status", "charger_power", "charger_energy", "charger_current"];
  const BUTTONS = {
    "geely-card-strip": ["lock", "heat", "cool", "trunk", "find"],
    "geely-card-mini": ["lock", "heat", "cool"],
  };
  /* The words an option takes. */
  const CHOICES = {
    boot: ["auto", "true", "false"], rhd: ["auto", "false", "true"],
    charge_port: ["auto", "fl", "fr", "rl", "rr"], car_image_facing: ["left", "right"],
    nav_mode: ["navigate", "locate"],
    nav_travel: ["auto", "walking", "driving", "transit", "bicycling"],
    charge_time_format: ["min", "hm"],
  };
  const MAPS = { maps: "Google Maps", waze: "Waze", apple: "Apple Maps", here: "HERE WeGo" };

  /* Which options a card has, by group: the first one is always open and has
   * no title, and names in a list of their own share a line. */
  const COMMANDS = ["commands", "mdi:car-key", ["cooldown", "driving_lock"]];
  const LINKS = ["buttons", "mdi:gesture-tap-button", ["hide", "nav", "nav_mode", "nav_travel"]];
  const CHARGING = ["battery", "mdi:battery-charging", ["charge_time_format", ...CHARGER_FORM]];
  const looks = (...names) => ["looks", "mdi:palette", names];
  const ABOVE = ["animations", "rhd", "boot", ["tire_low", "tire_flat"]];
  const TITLE = ["", "", ["prefix", "name", "hide_name", "language"]];
  const PRESSED = ["buttons", "nav_mode", "nav_travel"];
  const FORMS = {
    "geely-card": [TITLE, looks("car_image", "car_image_facing", "boot"), LINKS, CHARGING, COMMANDS],
    "geely-card-top": [TITLE, looks(...ABOVE), LINKS, CHARGING, COMMANDS],
    "geely-card-3d": [TITLE, looks(["paint", "color"], "transparent", "charge_port", ...ABOVE),
      LINKS, CHARGING, COMMANDS],
    "geely-card-compact": [TITLE, looks("car_image", "car_image_facing", "boot"),
      ["buttons", LINKS[1], PRESSED],
      ["battery", CHARGING[1], ["battery_size", "battery_bold", "show_parked", "charging_countdown",
        ...CHARGER_FORM]],
      COMMANDS],
    "geely-card-strip": [["", "", ["prefix", "language", ...PRESSED]], looks("boot"), COMMANDS],
    "geely-card-mini": [["", "", [...TITLE[2], ...PRESSED]], looks("boot"), COMMANDS],
  };

  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  /* A colour as the picker has it, or nothing for a word that is none. */
  const rgb = (css) => {
    const pen = document.createElement("canvas").getContext("2d");
    const read = (first) => { pen.fillStyle = first; pen.fillStyle = css; return pen.fillStyle; };
    const hex = read("#000000");
    return hex === read("#ffffff") && /^#[0-9a-f]{6}$/.test(hex)
      ? [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16)) : undefined;
  };

  /* The cards' languages by the names of those who speak them, which Home
   * Assistant has for its own list: a frontend that brings Intl.DisplayNames
   * along knows them in the page's language only. */
  const TAGS = { pt: "pt-BR", sr: "sr-Latn", zh: "zh-Hans" };
  const languages = (codes, hass) => codes.map((value) => {
    const tag = TAGS[value] || value;
    const known = ((hass.translationMetadata || {}).translations || {})[tag];
    let label = known && known.nativeName;
    if (!label) try { label = new Intl.DisplayNames([tag], { type: "language" }).of(tag); } catch (err) { label = value; }
    return { value, label };
  }).sort((a, b) => a.label.localeCompare(b.label));

  /* ----------------------------------------------------------- form ----- */
  /* Makes the form, out of what the cards have (`kit`, from geely-card.js). */
  const install = ({ STR, MORE_WORDS, wordsComing, base }) => {
    for (const lang in WORDS) Object.assign(STR[lang], WORDS[lang]);
    // The language a card reads out of `language:`, or of the profile.
    const langOf = (language, hass) => base._lang.call({ _config: { language } }, hass);
    const CODES = [...new Set([...Object.keys(STR), ...MORE_WORDS])];

    class GeelyCardForm extends HTMLElement {
      setConfig(config) {
        this._config = config || {};
        this._update();
      }

      /* It comes with every change in the home, and the fields only ask for
       * the language and the cars. */
      set hass(hass) {
        const was = this._hass;
        this._hass = hass;
        if (this._form && ["entities", "devices", "locale", "language", "config"].every((k) => was[k] === hass[k])) {
          this._form.hass = hass;
        } else this._update();
      }

      /* Also when the words of the page's language have come (wordsComing). */
      _update() {
        if (!this._hass || !this._config) return;
        const lang = this._lang(this._hass);
        wordsComing(lang, this);
        if (!this._form) {
          this.style.display = "block";
          this._form = document.createElement("ha-form");
          this._form.addEventListener("value-changed", (ev) => {
            ev.stopPropagation();
            this._changed(ev.detail.value);
          });
          this.appendChild(this._form);
        }
        const form = this._form, data = this._data(), schema = this._schema(data);
        form.hass = this._hass;
        if (this._words !== (STR[lang] || STR.en)) {
          this._words = STR[lang] || STR.en;
          form.computeLabel = ({ name }) => this._t(name === "charge_time_format" ? "row.time_to_full" : `form.${name}`, name);
          form.computeHelper = (field) => this._help(field.name);
        }
        // The same fields stay the ones they are: a list that is open would shut.
        if (!same(schema, this._schemaOf)) form.schema = this._schemaOf = schema;
        form.data = data;
      }

      _help(name) {
        const key = { tire_low: "tire.help", tire_flat: "tire.help", nav: "buttons.help", rhd: "by_country",
          boot: "by_country", charge_port: "by_name" }[name] || `${name}.help`;
        return this._t(name === "buttons" && !BUTTONS[this.card] ? "form.buttons.six" : `form.${key}`, "") || undefined;
      }

      _unset(name) {
        return (name === "buttons" && BUTTONS[this.card]) || UNSET[name];
      }

      /* Every option of this card as its field shows it: what is set, read as
       * the card reads it, or what holds without. */
      _chargerValue(name) {
        const raw = this._config.charger;
        if (name === "charger") return raw === false ? false : true;
        const key = name.slice("charger_".length);
        if (raw && typeof raw === "object" && raw[key]) return String(raw[key]);
        if (this._config[name]) return String(this._config[name]);
        return "";
      }

      _data() {
        const c = { ...this._config, paint: this._config.color && rgb(String(this._config.color)) }, data = {};
        for (const name of FORMS[this.card].flatMap(([, , names]) => names.flat())) {
          if (name === "charger" || CHARGER_FIELDS.includes(name)) {
            data[name] = this._chargerValue(name);
            continue;
          }
          const v = c[name], none = name === this._empty ? undefined : this._unset(name);
          data[name] = v === undefined || v === null || v === "" ? none
            : name === "paint" ? v
            : name === "language" ? langOf(v)
            : Array.isArray(none) ? (Array.isArray(v) ? v.map((n) => String(n).toLowerCase()) : none)
            : typeof none === "number" ? (isFinite(Number(v)) ? Number(v) : none)
            : typeof none === "boolean" ? (none ? v !== false : !!v)
            : CHOICES[name] ? CHOICES[name].find((n) => n === String(v).toLowerCase()
              && (typeof v === "boolean") === (n === "true" || n === "false"))
            : String(v);
        }
        return data;
      }

      /* The cars of this integration: the word `prefix:` takes, and the name. */
      _cars() {
        const { entities = {}, devices = {} } = this._hass, own = {};
        for (const id in entities) {
          const e = entities[id];
          if (e.platform === "geely_connect" && e.device_id) (own[e.device_id] || (own[e.device_id] = {}))[id] = e;
        }
        return Object.keys(own).map((device) => {
          const slug = this._detectPrefix({ entities: own[device] }), at = devices[device] || {};
          return { value: slug, label: at.name_by_user || at.name || slug };
        }).filter((car) => car.value);
      }

      /* What a name in a list of buttons or rows is called on the card. */
      _named(name, listed) {
        const word = {
          heat: "action.rapid_heat", cool: "action.rapid_cool", refresh: "action.sync",
          seat_heating: "section.seat_heating", seat_cooling: "section.seat_cooling",
          header: "form.hide.header", details: "form.hide.details",
          charging: "tooltip.charging_toggle",
        }[name] || `action.${name}`;
        return MAPS[name] || (name === "trunk" ? this._bootWord()
          : name === "lock" && listed ? `${this._t("action.lock")} / ${this._t("action.unlock")}`
          : this._t(word, name));
      }

      /* The field of an option, or nothing where it would have no effect. */
      _field(name, data) {
        const pick = (names, label, more) => ({ select: { mode: "dropdown", ...more,
          options: names.map((value) => ({ value, label: label(value) })) } });
        const several = { multiple: true, reorder: true };
        const maps = (data.nav || data.buttons || []).some((n) => MAPS[n]);
        const number = (max, unit, step = 1) => ({ number: { min: 0, max, step, mode: "box", unit_of_measurement: unit } });
        const words = { true: this._t("boot.boot"), false: this._t("boot.trunk") };
        const own = (value) => (value === "auto" ? this._t("form.auto")
          : name === "boot" ? words[value]
          : value === "min" ? this._iso("249 min")
          : value === "hm" ? this._t("time.hours_minutes", "", { h: 4, m: 9 })
          : this._t(`form.${name}.${value}`));
        const cars = name === "prefix" ? this._cars() : [];
        if (data.prefix && !cars.some((car) => car.value === data.prefix)) cars.push({ value: data.prefix, label: data.prefix });
        const selector = {
          prefix: () => (cars.length > 1 || data.prefix) && { select: { mode: "dropdown", options: cars } },
          name: () => ({ text: {} }),
          language: () => ({ select: { mode: "dropdown", options: [
            { value: "auto", label: this._t("form.language.auto") }, ...languages(CODES, this._hass)] } }),
          color: () => ({ text: {} }),
          paint: () => ({ color_rgb: {} }),
          car_image: () => ({ text: {} }),
          car_image_facing: () => data.car_image && pick(CHOICES[name], own),
          boot: () => (words.true !== words.false || data.boot !== "auto") && pick(CHOICES[name], own),
          tire_low: () => number(400, "kPa"),
          tire_flat: () => number(400, "kPa"),
          buttons: () => pick(["lock", "heat", "cool", "defrost", "trunk", "frunk", "find", "charging",
            "climate", "refresh", ...Object.keys(MAPS)], (n) => this._named(n, true), several),
          hide: () => pick(["lock", "unlock", "climate", "defrost", "vent", "trunk", "frunk", "find", "refresh",
            "seat_heating", "seat_cooling", ...(this.card === "geely-card-3d" ? ["header", "details"] : [])],
          (n) => this._named(n), { multiple: true }),
          nav: () => pick(Object.keys(MAPS), (n) => MAPS[n], several),
          nav_mode: () => maps && pick(CHOICES[name], own),
          nav_travel: () => maps && data.nav_mode !== "locate" && pick(CHOICES[name], own),
          battery_size: () => number(120, "px"),
          battery_bold: () => data.battery_size > 0 && { boolean: {} },
          cooldown: () => number(60, "s", "any"),
          charger: () => ({ boolean: {} }),
          charger_switch: () => data.charger !== false && { entity: { domain: "switch" } },
          charger_start: () => data.charger !== false && { entity: { domain: "button" } },
          charger_stop: () => data.charger !== false && { entity: { domain: "button" } },
          charger_status: () => data.charger !== false && { entity: { domain: ["sensor", "binary_sensor"] } },
          charger_power: () => data.charger !== false && { entity: { domain: "sensor" } },
          charger_energy: () => data.charger !== false && { entity: { domain: "sensor" } },
          charger_current: () => data.charger !== false && { entity: { domain: "number" } },
        }[name] || (() => (CHOICES[name] ? pick(CHOICES[name], own) : { boolean: {} }));
        const made = selector();
        return made ? [{ name, selector: made }] : [];
      }

      _schema(data) {
        const fields = (names) => names.flatMap((name) => (Array.isArray(name)
          ? [{ type: "grid", name: "", schema: fields(name) }] : this._field(name, data)));
        return FORMS[this.card].flatMap(([group, icon, names]) => {
          const schema = fields(names);
          return !group ? schema : !schema.length ? [] : [{
            type: "expandable", name: "", title: this._t(`form.group.${group}`), icon, flatten: true, schema }];
        });
      }

      /* A number that was deleted, most likely to type another. What holds
       * without it would come back at once and the next digits join it: 190
       * and then 200 made 190200. So the field stays empty until it is left. */
      _emptied(name) {
        let field = document.activeElement;
        while (field && field.shadowRoot && field.shadowRoot.activeElement) field = field.shadowRoot.activeElement;
        if (!field || field.localName !== "input") return;
        this._empty = name;
        field.addEventListener("blur", () => { this._empty = null; this._update(); }, { once: true });
      }

      /* Into the card's config goes what was changed, and an option put back
       * to what holds without it goes out of there. */
      _changed(value) {
        const was = this._data(), config = { ...this._config };
        for (const name of Object.keys(was)) {
          let v = value[name];
          if (same(v, was[name])) continue;
          if (typeof this._unset(name) === "number" && (v === undefined || v === null)) this._emptied(name);
          else if (name === this._empty) this._empty = null;
          if (name === "paint" && v) config.color = `#${v.map((n) => n.toString(16).padStart(2, "0")).join("")}`;
          else if (name === "charger" || CHARGER_FIELDS.includes(name)) this._writeCharger(config, name, v);
          else if (v === undefined || v === null || v === "" || same(v, this._unset(name))) delete config[name];
          else config[name] = CHOICES[name] && /^(true|false)$/.test(v) ? v === "true" : v;
        }
        if (same(config, this._config)) return;
        this._config = config;
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
      }

      _writeCharger(config, name, value) {
        CHARGER_FIELDS.forEach((field) => { delete config[field]; });
        if (name === "charger") {
          if (value === false) config.charger = false;
          else if (config.charger === false) delete config.charger;
          return;
        }
        const key = name.slice("charger_".length);
        const next = (config.charger && typeof config.charger === "object") ? { ...config.charger } : {};
        if (value === undefined || value === null || value === "") delete next[key];
        else next[key] = String(value);
        if (Object.keys(next).length) config.charger = next;
        else if (config.charger !== false) delete config.charger;
      }
    }
    // The cards' own way to their words and their car; the language is the
    // one Home Assistant is read in, whatever the card's.
    for (const name of ["_t", "_bootWord", "_caps", "_iso", "_fromRight", "_detectPrefix"]) GeelyCardForm.prototype[name] = base[name];
    GeelyCardForm.prototype._lang = (hass) => langOf("", hass);
    return GeelyCardForm;
  };

  // geely-card.js listens for this while it loads the file.
  window.dispatchEvent(new CustomEvent("geely-card-form", { detail: install }));
})();
