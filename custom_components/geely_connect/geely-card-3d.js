/* Geely Connect's 3D card: the car itself, to turn and to look at closely,
 * with each part's state on it and its actions a long press away.
 *
 *   type: custom:geely-card-3d
 *
 * geely-card.js registers that card and loads this file the first time one
 * is about to be seen; on its own this file puts nothing on the page. It
 * holds the card's words, the model of the car, the WebGL view that draws it
 * and the card round the view. That card is made out of the one from above:
 * its entities, its options, the way it sends a command and the driving lock
 * are that card's own, in geely-card.js.
 *
 * The model is built here from curves and drawn by the browser's own WebGL:
 * no library, no model file, no picture, and nothing fetched. */
"use strict";

(() => {
  /* ---------------------------------------------------------- words ----- */
  /* This card's own words, beside the ones it shares with the other cards:
   * they join the table in geely-card.js when the card is put in (install).
   * Every language has every key, as there. */
  const WORDS = {
    en: {
      "card3d.door_driver": "Driver door",
      "card3d.door_passenger": "Passenger door",
      "card3d.door_rear_left": "Rear left door",
      "card3d.door_rear_right": "Rear right door",
      "card3d.tire_fl": "Front left tire",
      "card3d.tire_fr": "Front right tire",
      "card3d.tire_rl": "Rear left tire",
      "card3d.tire_rr": "Rear right tire",
      "card3d.doors": "Doors",
      "card3d.cabin": "Cabin",
      "card3d.lights": "Lights",
      "card3d.charge_port": "Charge port",
      "card3d.window_open": "Window open",
      "card3d.unplugged": "Unplugged",
      "card3d.on": "on",
      "card3d.n_flat": "{count} flat",
      "card3d.n_low": "{count} low",
      "card3d.tires_ok": "OK",
      "card3d.view": "The car in 3D. Drag or use the arrow keys to turn it, plus and minus to zoom",
      "card3d.closer": "Closer",
      "card3d.further": "Further",
      "card3d.whole": "Whole car",
      "card3d.hold": "Hold a part for its actions",
      "card3d.wheel": "Ctrl + scroll to zoom",
      "card3d.car_wide": "Lock, Unlock and the windows act on the whole car.",
      "card3d.tires_note": "Pressures as the car last reported them.",
      "card3d.no_frunk": "This car has no remote release for the hood.",
      "card3d.find_note": "Find makes the car flash and sound, so it can be spotted.",
      "card3d.release": "Release",
      "card3d.cancel": "Cancel",
      "card3d.sent": "Sent: {name}",
      "card3d.whole_car": "This acts on the whole car.",
      "card3d.by_hand": "The gate is then lifted by hand.",
      "card3d.no_action": "Nothing to do here from afar: this part only reports.",
      "card3d.open_windows": "Open windows",
      "card3d.close_windows": "Close windows",
      "card3d.open_sunroof": "Open sunroof",
      "card3d.close_sunroof": "Close sunroof",
      "card3d.open_shade": "Open shade",
      "card3d.close_shade": "Close shade",
      "card3d.schedule_on": "Schedule on",
      "card3d.schedule_off": "Schedule off",
      "card3d.climate_on": "Start climate",
      "card3d.climate_off": "Stop climate",
      "card3d.end_heat": "End rapid heat",
      "card3d.end_cool": "End rapid cool",
      "card3d.defrost_on": "Start defrost",
      "card3d.defrost_off": "Stop defrost",
      "card3d.ask_lock": "Lock all the doors?",
      "card3d.ask_unlock": "Unlock all the doors?",
      "card3d.ask_open_windows": "Open all the windows?",
      "card3d.ask_close_windows": "Close all the windows?",
      "card3d.ask_open_sunroof": "Open the sunroof?",
      "card3d.ask_close_sunroof": "Close the sunroof?",
      "card3d.ask_open_shade": "Open the shade?",
      "card3d.ask_close_shade": "Close the shade?",
      "card3d.ask_frunk": "Release the hood?",
      "card3d.ask_trunk": "Release the {word} latch?",
      "card3d.ask_start": "Start charging?",
      "card3d.ask_stop": "Stop charging?",
      "card3d.ask_schedule_on": "Turn the charging schedule on?",
      "card3d.ask_schedule_off": "Turn the charging schedule off?",
      "card3d.ask_climate_on": "Turn the climate on?",
      "card3d.ask_climate_off": "Turn the climate off?",
      "card3d.ask_heat": "Start rapid heating?",
      "card3d.ask_end_heat": "End rapid heating?",
      "card3d.ask_cool": "Start rapid cooling? It opens the windows a crack.",
      "card3d.ask_end_cool": "End rapid cooling?",
      "card3d.ask_defrost_on": "Turn the defrost on?",
      "card3d.ask_defrost_off": "Turn the defrost off?",
      "card3d.ask_find": "Flash the lights and sound the horn?",
    },
    th: {
      "card3d.door_driver": "ประตูคนขับ",
      "card3d.door_passenger": "ประตูผู้โดยสาร",
      "card3d.door_rear_left": "ประตูหลังซ้าย",
      "card3d.door_rear_right": "ประตูหลังขวา",
      "card3d.tire_fl": "ยางหน้าซ้าย",
      "card3d.tire_fr": "ยางหน้าขวา",
      "card3d.tire_rl": "ยางหลังซ้าย",
      "card3d.tire_rr": "ยางหลังขวา",
      "card3d.doors": "ประตู",
      "card3d.cabin": "ห้องโดยสาร",
      "card3d.lights": "ไฟ",
      "card3d.charge_port": "ช่องชาร์จ",
      "card3d.window_open": "กระจกเปิดอยู่",
      "card3d.unplugged": "ไม่ได้เสียบปลั๊ก",
      "card3d.on": "เปิด",
      "card3d.n_flat": "แบน {count} เส้น",
      "card3d.n_low": "ลมต่ำ {count} เส้น",
      "card3d.tires_ok": "ปกติ",
      "card3d.view": "รถแบบ 3 มิติ ลากหรือใช้ปุ่มลูกศรเพื่อหมุน ใช้ปุ่มบวกและลบเพื่อซูม",
      "card3d.closer": "ซูมเข้า",
      "card3d.further": "ซูมออก",
      "card3d.whole": "ทั้งคัน",
      "card3d.hold": "กดส่วนของรถค้างไว้เพื่อดูคำสั่ง",
      "card3d.wheel": "Ctrl + หมุนล้อเมาส์เพื่อซูม",
      "card3d.car_wide": "ล็อก ปลดล็อก และกระจก มีผลกับรถทั้งคัน",
      "card3d.tires_note": "แรงดันลมตามที่รถรายงานล่าสุด",
      "card3d.no_frunk": "รถคันนี้ปลดสลักฝากระโปรงจากระยะไกลไม่ได้",
      "card3d.find_note": "ค้นหา จะทำให้รถกะพริบไฟและส่งเสียง เพื่อให้หารถเจอ",
      "card3d.release": "ปลดสลัก",
      "card3d.cancel": "ยกเลิก",
      "card3d.sent": "ส่งแล้ว: {name}",
      "card3d.whole_car": "มีผลกับรถทั้งคัน",
      "card3d.by_hand": "จากนั้นยกฝาท้ายขึ้นด้วยมือ",
      "card3d.no_action": "ส่วนนี้สั่งงานจากระยะไกลไม่ได้ มีแต่รายงานสถานะ",
      "card3d.open_windows": "เปิดกระจก",
      "card3d.close_windows": "ปิดกระจก",
      "card3d.open_sunroof": "เปิดซันรูฟ",
      "card3d.close_sunroof": "ปิดซันรูฟ",
      "card3d.open_shade": "เปิดม่านบังแดด",
      "card3d.close_shade": "ปิดม่านบังแดด",
      "card3d.schedule_on": "เปิดใช้การตั้งเวลา",
      "card3d.schedule_off": "ปิดใช้การตั้งเวลา",
      "card3d.climate_on": "เปิดแอร์",
      "card3d.climate_off": "ปิดแอร์",
      "card3d.end_heat": "ปิดโหมดอุ่นเร็ว",
      "card3d.end_cool": "ปิดโหมดเย็นเร็ว",
      "card3d.defrost_on": "เปิดไล่ฝ้า",
      "card3d.defrost_off": "ปิดไล่ฝ้า",
      "card3d.ask_lock": "ล็อกประตูทุกบานไหม?",
      "card3d.ask_unlock": "ปลดล็อกประตูทุกบานไหม?",
      "card3d.ask_open_windows": "เปิดกระจกทุกบานไหม?",
      "card3d.ask_close_windows": "ปิดกระจกทุกบานไหม?",
      "card3d.ask_open_sunroof": "เปิดซันรูฟไหม?",
      "card3d.ask_close_sunroof": "ปิดซันรูฟไหม?",
      "card3d.ask_open_shade": "เปิดม่านบังแดดไหม?",
      "card3d.ask_close_shade": "ปิดม่านบังแดดไหม?",
      "card3d.ask_frunk": "ปลดสลักฝากระโปรงไหม?",
      "card3d.ask_trunk": "ปลดสลัก{word}ไหม?",
      "card3d.ask_start": "เริ่มชาร์จไหม?",
      "card3d.ask_stop": "หยุดชาร์จไหม?",
      "card3d.ask_schedule_on": "เปิดใช้การตั้งเวลาชาร์จไหม?",
      "card3d.ask_schedule_off": "ปิดใช้การตั้งเวลาชาร์จไหม?",
      "card3d.ask_climate_on": "เปิดแอร์ไหม?",
      "card3d.ask_climate_off": "ปิดแอร์ไหม?",
      "card3d.ask_heat": "เปิดโหมดอุ่นเร็วไหม?",
      "card3d.ask_end_heat": "ปิดโหมดอุ่นเร็วไหม?",
      "card3d.ask_cool": "เปิดโหมดเย็นเร็วไหม? กระจกจะแง้มเปิดเล็กน้อย",
      "card3d.ask_end_cool": "ปิดโหมดเย็นเร็วไหม?",
      "card3d.ask_defrost_on": "เปิดไล่ฝ้าไหม?",
      "card3d.ask_defrost_off": "ปิดไล่ฝ้าไหม?",
      "card3d.ask_find": "กะพริบไฟและบีบแตรไหม?",
    },
    it: {
      "card3d.door_driver": "Porta del guidatore",
      "card3d.door_passenger": "Porta del passeggero",
      "card3d.door_rear_left": "Porta posteriore sinistra",
      "card3d.door_rear_right": "Porta posteriore destra",
      "card3d.tire_fl": "Pneumatico anteriore sinistro",
      "card3d.tire_fr": "Pneumatico anteriore destro",
      "card3d.tire_rl": "Pneumatico posteriore sinistro",
      "card3d.tire_rr": "Pneumatico posteriore destro",
      "card3d.doors": "Porte",
      "card3d.cabin": "Abitacolo",
      "card3d.lights": "Luci",
      "card3d.charge_port": "Presa di ricarica",
      "card3d.window_open": "Finestrino aperto",
      "card3d.unplugged": "Scollegata",
      "card3d.on": "acceso",
      "card3d.n_flat": "A terra: {count}",
      "card3d.n_low": "Sgonfi: {count}",
      "card3d.tires_ok": "OK",
      "card3d.view": "L'auto in 3D. Trascina o usa i tasti freccia per girarla, più e meno per lo zoom",
      "card3d.closer": "Più vicino",
      "card3d.further": "Più lontano",
      "card3d.whole": "Tutta l'auto",
      "card3d.hold": "Tieni premuta una parte per le sue azioni",
      "card3d.wheel": "Ctrl + rotella per lo zoom",
      "card3d.car_wide": "Blocca, Sblocca e i finestrini agiscono su tutta l'auto.",
      "card3d.tires_note": "Le pressioni sono le ultime comunicate dall'auto.",
      "card3d.no_frunk": "Quest'auto non ha lo sgancio a distanza del cofano.",
      "card3d.find_note": "«Trova» fa lampeggiare e suonare l'auto, per individuarla.",
      "card3d.release": "Sgancia",
      "card3d.cancel": "Annulla",
      "card3d.sent": "Inviato: {name}",
      "card3d.whole_car": "Agisce su tutta l'auto.",
      "card3d.by_hand": "Il portellone si solleva poi a mano.",
      "card3d.no_action": "Niente da comandare a distanza: questa parte riporta solo il suo stato.",
      "card3d.open_windows": "Apri i finestrini",
      "card3d.close_windows": "Chiudi i finestrini",
      "card3d.open_sunroof": "Apri il tettuccio",
      "card3d.close_sunroof": "Chiudi il tettuccio",
      "card3d.open_shade": "Apri la tendina",
      "card3d.close_shade": "Chiudi la tendina",
      "card3d.schedule_on": "Attiva il programma",
      "card3d.schedule_off": "Disattiva il programma",
      "card3d.climate_on": "Accendi il clima",
      "card3d.climate_off": "Spegni il clima",
      "card3d.end_heat": "Ferma il riscaldamento rapido",
      "card3d.end_cool": "Ferma il raffreddamento rapido",
      "card3d.defrost_on": "Avvia lo sbrinamento",
      "card3d.defrost_off": "Ferma lo sbrinamento",
      "card3d.ask_lock": "Bloccare tutte le porte?",
      "card3d.ask_unlock": "Sbloccare tutte le porte?",
      "card3d.ask_open_windows": "Aprire tutti i finestrini?",
      "card3d.ask_close_windows": "Chiudere tutti i finestrini?",
      "card3d.ask_open_sunroof": "Aprire il tettuccio?",
      "card3d.ask_close_sunroof": "Chiudere il tettuccio?",
      "card3d.ask_open_shade": "Aprire la tendina?",
      "card3d.ask_close_shade": "Chiudere la tendina?",
      "card3d.ask_frunk": "Sganciare il cofano?",
      "card3d.ask_trunk": "Sganciare il fermo del {word}?",
      "card3d.ask_start": "Avviare la ricarica?",
      "card3d.ask_stop": "Fermare la ricarica?",
      "card3d.ask_schedule_on": "Attivare il programma di ricarica?",
      "card3d.ask_schedule_off": "Disattivare il programma di ricarica?",
      "card3d.ask_climate_on": "Accendere il clima?",
      "card3d.ask_climate_off": "Spegnere il clima?",
      "card3d.ask_heat": "Avviare il riscaldamento rapido?",
      "card3d.ask_end_heat": "Fermare il riscaldamento rapido?",
      "card3d.ask_cool": "Avviare il raffreddamento rapido? Apre di poco i finestrini.",
      "card3d.ask_end_cool": "Fermare il raffreddamento rapido?",
      "card3d.ask_defrost_on": "Avviare lo sbrinamento?",
      "card3d.ask_defrost_off": "Fermare lo sbrinamento?",
      "card3d.ask_find": "Far lampeggiare le luci e suonare il clacson?",
    },
    bg: {
      "card3d.door_driver": "Врата на шофьора",
      "card3d.door_passenger": "Врата на пътника",
      "card3d.door_rear_left": "Задна лява врата",
      "card3d.door_rear_right": "Задна дясна врата",
      "card3d.tire_fl": "Предна лява гума",
      "card3d.tire_fr": "Предна дясна гума",
      "card3d.tire_rl": "Задна лява гума",
      "card3d.tire_rr": "Задна дясна гума",
      "card3d.doors": "Врати",
      "card3d.cabin": "Купе",
      "card3d.lights": "Светлини",
      "card3d.charge_port": "Порт за зареждане",
      "card3d.window_open": "Отворен прозорец",
      "card3d.unplugged": "Изключен кабел",
      "card3d.on": "вкл.",
      "card3d.n_flat": "Спукани: {count}",
      "card3d.n_low": "Меки: {count}",
      "card3d.tires_ok": "OK",
      "card3d.view": "Колата в 3D. Плъзнете или използвайте стрелките, за да я завъртите, плюс и минус за мащаб",
      "card3d.closer": "По-близо",
      "card3d.further": "По-далеч",
      "card3d.whole": "Цялата кола",
      "card3d.hold": "Задръжте върху част от колата, за да видите командите",
      "card3d.wheel": "Ctrl + колелце за мащаб",
      "card3d.car_wide": "Заключването, отключването и командите за прозорците важат за цялата кола.",
      "card3d.tires_note": "Наляганията са последните, които колата е съобщила.",
      "card3d.no_frunk": "Предният капак на тази кола не се освобождава дистанционно.",
      "card3d.find_note": "С „Намери“ колата мига и издава звук, за да я откриете.",
      "card3d.release": "Освободи",
      "card3d.cancel": "Отказ",
      "card3d.sent": "Изпратено: {name}",
      "card3d.whole_car": "Важи за цялата кола.",
      "card3d.by_hand": "След това капакът на багажника се вдига на ръка.",
      "card3d.no_action": "Тук няма какво да се управлява отдалеч: тази част само показва състоянието си.",
      "card3d.open_windows": "Отвори прозорците",
      "card3d.close_windows": "Затвори прозорците",
      "card3d.open_sunroof": "Отвори люка",
      "card3d.close_sunroof": "Затвори люка",
      "card3d.open_shade": "Отвори щората",
      "card3d.close_shade": "Затвори щората",
      "card3d.schedule_on": "Включи графика",
      "card3d.schedule_off": "Изключи графика",
      "card3d.climate_on": "Пусни климатика",
      "card3d.climate_off": "Спри климатика",
      "card3d.end_heat": "Спри бързото затопляне",
      "card3d.end_cool": "Спри бързото охлаждане",
      "card3d.defrost_on": "Пусни размразяването",
      "card3d.defrost_off": "Спри размразяването",
      "card3d.ask_lock": "Да се заключат ли всички врати?",
      "card3d.ask_unlock": "Да се отключат ли всички врати?",
      "card3d.ask_open_windows": "Да се отворят ли всички прозорци?",
      "card3d.ask_close_windows": "Да се затворят ли всички прозорци?",
      "card3d.ask_open_sunroof": "Да се отвори ли люкът?",
      "card3d.ask_close_sunroof": "Да се затвори ли люкът?",
      "card3d.ask_open_shade": "Да се отвори ли щората?",
      "card3d.ask_close_shade": "Да се затвори ли щората?",
      "card3d.ask_frunk": "Да се освободи ли предният капак?",
      "card3d.ask_trunk": "Да се освободи ли капакът на багажника?",
      "card3d.ask_start": "Да започне ли зареждането?",
      "card3d.ask_stop": "Да спре ли зареждането?",
      "card3d.ask_schedule_on": "Да се включи ли графикът за зареждане?",
      "card3d.ask_schedule_off": "Да се изключи ли графикът за зареждане?",
      "card3d.ask_climate_on": "Да се пусне ли климатикът?",
      "card3d.ask_climate_off": "Да се спре ли климатикът?",
      "card3d.ask_heat": "Да започне ли бързото затопляне?",
      "card3d.ask_end_heat": "Да спре ли бързото затопляне?",
      "card3d.ask_cool": "Да започне ли бързото охлаждане? То открехва прозорците.",
      "card3d.ask_end_cool": "Да спре ли бързото охлаждане?",
      "card3d.ask_defrost_on": "Да се пусне ли размразяването?",
      "card3d.ask_defrost_off": "Да се спре ли размразяването?",
      "card3d.ask_find": "Да мигнат ли светлините и да прозвучи ли клаксонът?",
    },
    pt: {
      "card3d.door_driver": "Porta do motorista",
      "card3d.door_passenger": "Porta do passageiro",
      "card3d.door_rear_left": "Porta traseira esquerda",
      "card3d.door_rear_right": "Porta traseira direita",
      "card3d.tire_fl": "Pneu dianteiro esquerdo",
      "card3d.tire_fr": "Pneu dianteiro direito",
      "card3d.tire_rl": "Pneu traseiro esquerdo",
      "card3d.tire_rr": "Pneu traseiro direito",
      "card3d.doors": "Portas",
      "card3d.cabin": "Cabine",
      "card3d.lights": "Luzes",
      "card3d.charge_port": "Tomada de carga",
      "card3d.window_open": "Vidro aberto",
      "card3d.unplugged": "Desconectado",
      "card3d.on": "ligado",
      "card3d.n_flat": "{count} furado(s)",
      "card3d.n_low": "{count} baixo(s)",
      "card3d.tires_ok": "OK",
      "card3d.view": "O carro em 3D. Arraste ou use as setas para girar, mais e menos para o zoom",
      "card3d.closer": "Mais perto",
      "card3d.further": "Mais longe",
      "card3d.whole": "Carro inteiro",
      "card3d.hold": "Mantenha uma parte pressionada para ver as ações",
      "card3d.wheel": "Ctrl + rolagem para o zoom",
      "card3d.car_wide": "Travar, Destravar e os vidros valem para o carro inteiro.",
      "card3d.tires_note": "As pressões são as últimas que o carro informou.",
      "card3d.no_frunk": "Este carro não tem liberação remota do capô.",
      "card3d.find_note": "Localizar faz o carro piscar e buzinar, para ser encontrado.",
      "card3d.release": "Liberar",
      "card3d.cancel": "Cancelar",
      "card3d.sent": "Enviado: {name}",
      "card3d.whole_car": "Vale para o carro inteiro.",
      "card3d.by_hand": "Depois, a tampa traseira é levantada com a mão.",
      "card3d.no_action": "Não há o que comandar aqui à distância: esta parte só informa o próprio estado.",
      "card3d.open_windows": "Abrir os vidros",
      "card3d.close_windows": "Fechar os vidros",
      "card3d.open_sunroof": "Abrir o teto solar",
      "card3d.close_sunroof": "Fechar o teto solar",
      "card3d.open_shade": "Abrir a cortina",
      "card3d.close_shade": "Fechar a cortina",
      "card3d.schedule_on": "Ligar o agendamento",
      "card3d.schedule_off": "Desligar o agendamento",
      "card3d.climate_on": "Ligar o clima",
      "card3d.climate_off": "Desligar o clima",
      "card3d.end_heat": "Parar o aquecimento rápido",
      "card3d.end_cool": "Parar o resfriamento rápido",
      "card3d.defrost_on": "Ligar o desembaçador",
      "card3d.defrost_off": "Desligar o desembaçador",
      "card3d.ask_lock": "Travar todas as portas?",
      "card3d.ask_unlock": "Destravar todas as portas?",
      "card3d.ask_open_windows": "Abrir todos os vidros?",
      "card3d.ask_close_windows": "Fechar todos os vidros?",
      "card3d.ask_open_sunroof": "Abrir o teto solar?",
      "card3d.ask_close_sunroof": "Fechar o teto solar?",
      "card3d.ask_open_shade": "Abrir a cortina?",
      "card3d.ask_close_shade": "Fechar a cortina?",
      "card3d.ask_frunk": "Liberar o capô?",
      "card3d.ask_trunk": "Liberar a trava do {word}?",
      "card3d.ask_start": "Iniciar a carga?",
      "card3d.ask_stop": "Parar a carga?",
      "card3d.ask_schedule_on": "Ligar o agendamento da carga?",
      "card3d.ask_schedule_off": "Desligar o agendamento da carga?",
      "card3d.ask_climate_on": "Ligar o clima?",
      "card3d.ask_climate_off": "Desligar o clima?",
      "card3d.ask_heat": "Iniciar o aquecimento rápido?",
      "card3d.ask_end_heat": "Parar o aquecimento rápido?",
      "card3d.ask_cool": "Iniciar o resfriamento rápido? Ele abre uma fresta nos vidros.",
      "card3d.ask_end_cool": "Parar o resfriamento rápido?",
      "card3d.ask_defrost_on": "Ligar o desembaçador?",
      "card3d.ask_defrost_off": "Desligar o desembaçador?",
      "card3d.ask_find": "Piscar as luzes e tocar a buzina?",
    },
    he: {
      "card3d.door_driver": "דלת הנהג",
      "card3d.door_passenger": "דלת הנוסע",
      "card3d.door_rear_left": "דלת אחורית שמאלית",
      "card3d.door_rear_right": "דלת אחורית ימנית",
      "card3d.tire_fl": "צמיג קדמי שמאלי",
      "card3d.tire_fr": "צמיג קדמי ימני",
      "card3d.tire_rl": "צמיג אחורי שמאלי",
      "card3d.tire_rr": "צמיג אחורי ימני",
      "card3d.doors": "דלתות",
      "card3d.cabin": "קבינה",
      "card3d.lights": "אורות",
      "card3d.charge_port": "שקע הטעינה",
      "card3d.window_open": "חלון פתוח",
      "card3d.unplugged": "לא מחובר",
      "card3d.on": "פועל",
      "card3d.n_flat": "{count} עם תקר",
      "card3d.n_low": "{count} בלחץ נמוך",
      "card3d.tires_ok": "הכול תקין",
      "card3d.view": "הרכב בתלת-ממד. גרירה או מקשי החצים מסובבים את ההדמיה, ומקשי הפלוס והמינוס מגדילים ומקטינים אותה",
      "card3d.closer": "הגדלה",
      "card3d.further": "הקטנה",
      "card3d.whole": "חזרה לכל הרכב",
      "card3d.hold": "לחיצה ארוכה על חלק ברכב מציגה את הפעולות",
      "card3d.wheel": "גלילה עם Ctrl להגדלה ולהקטנה",
      "card3d.car_wide": "פקודות הנעילה והחלונות חלות על כל הרכב, לא על דלת אחת.",
      "card3d.tires_note": "לחץ האוויר בצמיגים לפי הדיווח האחרון של הרכב.",
      "card3d.no_frunk": "ברכב הזה אין שחרור מרחוק של מכסה המנוע.",
      "card3d.find_note": "הכפתור גורם לרכב להבהב באורות ולצפור, כדי שיהיה קל למצוא אותו.",
      "card3d.release": "שחרור",
      "card3d.cancel": "ביטול",
      "card3d.sent": "נשלח: {name}",
      "card3d.whole_car": "הפעולה חלה על כל הרכב.",
      "card3d.by_hand": "בתוך כמה שניות יש להרים את דלת תא המטען ביד, לפני שהנעילה חוזרת מעצמה.",
      "card3d.no_action": "אין כאן פעולה מרחוק: החלק הזה רק מדווח.",
      "card3d.open_windows": "פתיחת חלונות",
      "card3d.close_windows": "סגירת חלונות",
      "card3d.open_sunroof": "פתיחת חלון גג",
      "card3d.close_sunroof": "סגירת חלון גג",
      "card3d.open_shade": "פתיחת וילון",
      "card3d.close_shade": "סגירת וילון",
      "card3d.schedule_on": "הפעלת תזמון",
      "card3d.schedule_off": "כיבוי תזמון",
      "card3d.climate_on": "הפעלת מיזוג",
      "card3d.climate_off": "כיבוי מיזוג",
      "card3d.end_heat": "כיבוי חימום מהיר",
      "card3d.end_cool": "כיבוי קירור מהיר",
      "card3d.defrost_on": "הפעלת הפשרה",
      "card3d.defrost_off": "כיבוי הפשרה",
      "card3d.ask_lock": "לנעול את כל הדלתות?",
      "card3d.ask_unlock": "לפתוח את הנעילה של כל הדלתות?",
      "card3d.ask_open_windows": "לפתוח את כל החלונות?",
      "card3d.ask_close_windows": "לסגור את כל החלונות?",
      "card3d.ask_open_sunroof": "לפתוח את חלון הגג?",
      "card3d.ask_close_sunroof": "לסגור את חלון הגג?",
      "card3d.ask_open_shade": "לפתוח את הווילון?",
      "card3d.ask_close_shade": "לסגור את הווילון?",
      "card3d.ask_frunk": "לשחרר את מכסה המנוע?",
      "card3d.ask_trunk": "{word}: לשחרר את הנעילה?",
      "card3d.ask_start": "להתחיל טעינה?",
      "card3d.ask_stop": "לעצור את הטעינה?",
      "card3d.ask_schedule_on": "להפעיל את תזמון הטעינה?",
      "card3d.ask_schedule_off": "לכבות את תזמון הטעינה?",
      "card3d.ask_climate_on": "להפעיל את המיזוג?",
      "card3d.ask_climate_off": "לכבות את המיזוג?",
      "card3d.ask_heat": "להפעיל חימום מהיר?",
      "card3d.ask_end_heat": "לכבות את החימום המהיר?",
      "card3d.ask_cool": "להפעיל קירור מהיר? החלונות ייפתחו מעט.",
      "card3d.ask_end_cool": "לכבות את הקירור המהיר?",
      "card3d.ask_defrost_on": "להפעיל הפשרת שמשות?",
      "card3d.ask_defrost_off": "לכבות את הפשרת השמשות?",
      "card3d.ask_find": "להבהב באורות ולצפור?",
    },
  };

  /* ------------------------------------------------------- the 3D car ----- */
  /* A Geely-like electric crossover, built here from curves - no model file,
   * no library, nothing fetched. It is no one model: it takes the lines the
   * brand's electric cars share - a closed nose with the emblem on it, blade
   * lamps, black brackets round the corners, an arch of side glass in a
   * bright frame, roof rails, one lamp across the tail with the name under
   * it, pinwheel rims - and an EX5's size, 4.6 by 1.9 by 1.67 m.
   * Units are metres; x points forward, y up and z to the car's right. The
   * body is one surface: stations along the length, each a half section from
   * the underbody round the side, the glass and the roof to the centre line,
   * mirrored for the left. Every panel that opens is cut from that surface
   * along its stations and rows, so it closes flush, and turns about its own
   * hinge.
   * This function's own text is what the worker runs (modelFor), so it uses
   * nothing from outside itself. */
  const carMaker = () => {
    const { PI, sin, cos, sqrt, max, min, pow, exp, hypot } = Math;
    const clamp = (v, a, b) => max(a, min(b, v));
    const mix = (a, b, t) => a + (b - a) * t;
    const ramp = (a, b, v) => { const t = clamp((v - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
    const bump = (v, c, w) => exp(-(((v - c) / w) ** 2));
    const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
    const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const unit = (a) => { const l = hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
    const along = (p, n, k) => [p[0] + n[0] * k, p[1] + n[1] * k, p[2] + n[2] * k];

    /* A smooth curve through points that never overshoots them. */
    const curve = (...p) => {
      const n = p.length, d = [], m = [];
      for (let i = 0; i < n - 1; i++) d[i] = (p[i + 1][1] - p[i][1]) / (p[i + 1][0] - p[i][0]);
      m[0] = d[0]; m[n - 1] = d[n - 2];
      for (let i = 1; i < n - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : 2 * d[i - 1] * d[i] / (d[i - 1] + d[i]);
      return (x) => {
        if (x <= p[0][0]) return p[0][1];
        if (x >= p[n - 1][0]) return p[n - 1][1];
        let i = 0;
        while (x > p[i + 1][0]) i++;
        const h = p[i + 1][0] - p[i][0], t = (x - p[i][0]) / h, t2 = t * t, t3 = t2 * t;
        return (2 * t3 - 3 * t2 + 1) * p[i][1] + (t3 - 2 * t2 + t) * h * m[i]
          + (3 * t2 - 2 * t3) * p[i + 1][1] + (t3 - t2) * h * m[i + 1];
      };
    };

    // Axles, wheel centre height, wheel radius, the wheels' distance from
    // the middle and the arch cut round them.
    const AXF = 1.40, AXR = -1.33, WY = .374, WR = .374, WZ = .80, RA = .424;
    const XR = -2.04, XF = 2.03;                 // where the rounded ends begin
    const half = curve([XR, .866], [-1.82, .914], [-1.33, .948], [-.8, .94], [.8, .94], [1.40, .95],
      [1.75, .926], [XF, .874]);
    const belt = curve([XR, 1.115], [-1.76, 1.15], [-1.4, 1.158], [-1, 1.146], [-.5, 1.126], [0, 1.112],
      [.6, 1.102], [1.02, 1.097], [1.1, 1.093], [1.4, 1.07], [1.7, 1.03], [XF, .945]);
    const rail = curve([XR, 1.13], [-1.95, 1.236], [-1.855, 1.355], [-1.76, 1.455], [-1.66, 1.504],
      [-1.48, 1.54], [-1.2, 1.568], [-.8, 1.59], [-.4, 1.592], [0, 1.573], [.2, 1.54], [.5, 1.404],
      [.75, 1.268], [.98, 1.14], [1.06, 1.102]);
    const railZ = curve([XR, .80], [-1.95, .776], [-1.855, .75], [-1.76, .724], [-1.57, .704], [-1.2, .694],
      [-.5, .696], [0, .70], [.2, .71], [.5, .757], [.75, .803], [.98, .853], [1.06, .88]);
    const crown = curve([XR, 1.162], [-1.98, 1.242], [-1.90, 1.348], [-1.825, 1.44], [-1.755, 1.515],
      [-1.68, 1.558], [-1.52, 1.595], [-1.2, 1.636], [-.8, 1.66], [-.4, 1.665], [0, 1.643], [.15, 1.614],
      [.26, 1.575], [.5, 1.46], [.75, 1.326], [1.02, 1.188], [1.1, 1.172], [1.3, 1.158], [1.6, 1.128],
      [1.85, 1.08], [XF, 1.022]);
    const sill = curve([XR, .39], [-1.92, .335], [-1.78, .27], [1.85, .27], [1.95, .29], [XF, .325]);
    const trim = curve([XR, .45], [-1.8, .36], [-1.6, .338], [1.75, .338], [XF, .40]);
    const profile = curve([0, .95], [.16, .972], [.45, 1], [.74, .994], [.9, .974], [1, .944]);
    const axle = (x) => (x > 0 ? AXF : AXR);
    const arch = (x, r) => { const d = r * r - (x - axle(x)) ** 2; return d > 0 ? WY + sqrt(d) : -1; };
    /* Half the body's width at a height: a soft barrel, a lip round the
     * arches, a shoulder crease and a scoop along the doors. */
    const side = (x, y) => {
      const yb = belt(x), t = clamp((y - .26) / (yb - .26), 0, 1);
      return half(x) * profile(t)
        + .017 * bump(hypot(x - axle(x), y - WY), RA + .015, .085)
        + .010 * bump(y, yb - .115, .03)
        - .021 * bump(y, .545, .1) * ramp(-.95, -.7, x) * ramp(1.02, .78, x);
    };
    // A point on that side, `lift` off it, and the way it faces there; `s`
    // is 1 for the right side and -1 for the left.
    const onSide = (x, y, lift, s) => {
      const e = .01, dx = (side(x + e, y) - side(x - e, y)) / (2 * e), dy = (side(x, y + e) - side(x, y - e)) / (2 * e);
      const n = unit([-dx, -dy, 1]), p = along([x, y, side(x, y)], n, lift);
      return [[p[0], p[1], p[2] * s], [n[0], n[1], n[2] * s]];
    };

    /* What a surface is made of, by number, and its colour. The view's
     * materials (uM) are in the same order; the painted ones - PAINT, NOSE,
     * STERN and REAR - take the paint's colour instead. */
    const M = { PAINT: 0, CLAD: 1, BLACK: 2, INNER: 3, SEAT: 4, RUBBER: 5, RIM: 6, DARKRIM: 7, HEAD: 8, TAIL: 9,
      BLINK: 10, LENS: 11, PORT: 12, GAP: 13, GLASS: 14, SILVER: 15, NOSE: 16, STERN: 17, REAR: 18, STEEL: 19,
      SEATL: 20, SEATR: 21, AIR: 22, SHADE: 23, STEER: 24 };
    const COLOR = [
      [255, 255, 255], [36, 39, 44], [15, 17, 20], [44, 48, 55], [70, 76, 85],            // PAINT to SEAT
      [40, 43, 47], [205, 210, 217], [52, 57, 64], [250, 252, 255], [232, 32, 38],        // RUBBER to TAIL
      [255, 150, 30], [30, 34, 40], [47, 214, 164], [9, 10, 12], [15, 19, 24],            // BLINK to GLASS
      [206, 212, 219], [255, 255, 255], [255, 255, 255], [255, 255, 255], [92, 105, 120], // SILVER to STEEL
      [70, 76, 85], [70, 76, 85], [255, 255, 255], [206, 203, 196], [58, 63, 70],         // SEATL to STEER
    ];

    // Rows of a half section, by index: the underbody (0-3), the side from
    // the sill or arch (lo) over the trim's top (cl) to the belt, the glass
    // band (wb to wt) under the roof rail (edge), and the top to the middle.
    const FA = [.12, .34, .66], FB = [.2, .15, .118, .086, .045, 0], QC = [.97, .9, .79, .62, .42, .21, 0];
    const R = { lo: 4, cl: 5, belt: 14, wb: 15, wt: 18, edge: 19, q90: 21, q79: 22, mid: 26 };
    const section = (x, inArch) => {
      const lo = inArch ? arch(x, RA) : sill(x), yb = belt(x), fore = x >= 1.06;
      const cl = min(yb - .05, max(trim(x), arch(x, RA + .052), lo + .02));
      const zb = side(x, yb), ye = fore ? yb : max(yb, rail(x)), ze = fore ? zb : min(zb, railZ(x));
      const yc = max(crown(x), ye), h = ye - yb, low = mix(.2, lo, ramp(1.8, XF, Math.abs(x)));
      const P = [[0, low], [.6, low], [.6, max(low, lo)], [side(x, lo), lo], [side(x, lo), lo], [side(x, cl), cl]];
      const sq = min(1, (yb - cl) / .27), shoulder = yb - FB[0] * sq;
      FA.forEach((t) => { const y = mix(cl, shoulder, t); P.push([side(x, y), y]); });
      FB.forEach((o) => { const y = yb - o * sq; P.push([side(x, y), y]); });
      const w0 = min(.015, h * .3), w1 = h - min(.05, h * .35);
      [w0, mix(w0, w1, .36), mix(w0, w1, .7), w1, h].forEach((k) => {
        const t = h > 1e-4 ? k / h : 1;
        P.push([mix(zb, ze, t) + .02 * sin(PI * t) * min(1, h / .4), yb + k]);
      });
      QC.forEach((q) => P.push([ze * q, yc - (yc - ye) * pow(q, 2.3)]));
      return P;
    };

    // Stations: the panel cuts and enough between them, and the arches by
    // angle, their ends twice - once on the sill, once on the arch.
    const CUTS = [XR, -2.005, -1.755, -1.68, -1.3, -1.06, -1.02, -1, -.5, -.27, -.235, -.2, .1, .26, .79, 1.02,
      1.06, 1.1, XF];
    const BETWEEN = [-1.96, -1.90, -1.82, -1.6, -1.5, -1.4, -.86, -.7, -.38, -.06, .18, .38, .5, .62, .71, .88,
      .96, 1.22, 1.93];
    const stations = () => {
      const st = CUTS.map((x) => ({ x, o: 0, must: 1 }));
      for (const a of [AXR, AXF]) {
        for (let k = 0; k <= 14; k++) st.push({ x: a - RA * cos(PI * k / 14), o: 0, in: 1, must: k % 14 === 0 });
        st.push({ x: a - RA, o: -1, must: 1, out: 1 }, { x: a + RA, o: 1, must: 1, out: 1 });
      }
      BETWEEN.forEach((x) => st.push({ x, o: 0 }));
      st.sort((p, q) => p.x - q.x || p.o - q.o);
      return st.filter((s, i) => s.must || (st[i - 1].x < s.x - .022 && st[i + 1].x > s.x + .022))
        .map((s) => ({ x: s.x, in: !s.out && (s.in || Math.abs(s.x - axle(s.x)) < RA) }));
    };
    // The rounded ends: rings that shrink from the last station to a level
    // core line, along a blunt curve.
    const CAPF = { y: .64, l: .56, d: .245, n: 2.9 }, CAPR = { y: .69, l: .67, d: .20, n: 3.3 };
    const RINGS = 9;
    const columns = () => {
      const cols = stations().map((s) => ({ kind: "b", x: s.x, p: section(s.x, s.in).map(([z, y]) => [s.x, y, z]) }));
      const cap = (from, c, dir, kind) => {
        const out = [];
        for (let k = 1; k <= RINGS; k++) {
          const a = PI / 2 * k / RINGS, s = k === RINGS ? 0 : pow(cos(a), 2 / c.n), f = pow(sin(a), 2 / c.n);
          const p = from.p.map(([x, y, z]) => [x + dir * c.d * f, mix(c.y, y, s), mix(min(z, c.l), z, s)]);
          out.push({ kind, x: from.x + dir * c.d * f, k, p });
        }
        return out;
      };
      return [...cap(cols[0], CAPR, -1, "r").reverse(), ...cols, ...cap(cols[cols.length - 1], CAPF, 1, "f")];
    };

    /* Which part a cell of the surface belongs to, and what it is made of. */
    const doorAt = (x) => (x > -.235 && x < .79 ? "f" : x > -1.02 && x <= -.235 ? "r" : "");
    const tag = (kind, x, k, j, sd) => {
      if (kind === "f") return j >= R.q90 && k < 2 ? ["hood", M.PAINT] : ["body", M.NOSE];
      if (kind === "r") return j >= R.q90 ? ["trunk", M.PAINT] : ["body", M.STERN];
      if (j < 3) return ["body", M.CLAD];
      const d = doorAt(x), own = d ? d + sd : "body";
      if (j === R.lo) return ["body", M.CLAD];
      if (j < R.belt) return [own, M.PAINT];
      if (j < R.edge) {
        if (x > 1.06) return ["body", M.PAINT];
        // Behind the doors the shader draws the rear quarter window: a
        // rounded point in the paint (REAR in the view).
        if (x < -1.06) return ["body", x > -1.68 ? M.REAR : M.PAINT];
        if (j === R.wt) return ["body", M.PAINT];
        if (j === R.belt) return [own, M.SILVER];
        if (x > .79 || (x > -.27 && x < -.2) || (x > -1.06 && x < -1)) return [own, M.BLACK];
        return [own, M.GLASS];
      }
      if (j < R.q90) return ["body", M.PAINT];
      if (x > 1.1) return ["hood", M.PAINT];
      if (x > 1.02) return ["body", M.BLACK];
      if (x > .26) return ["body", M.GLASS];
      if (x > .1) return ["body", M.PAINT];
      if (x > -1.3) return j < R.q79 ? ["body", M.PAINT] : [x > -.5 ? "roof" : "body", M.GLASS];
      if (x > -1.68) return ["body", M.PAINT];
      if (x > -1.755 || x < -2.005) return ["trunk", M.PAINT];
      return ["trunk", j < R.q79 ? M.BLACK : M.GLASS];
    };

    /* Collects vertices per part, opaque and glass apart. A vertex is its
     * position, its normal, its material and, on a door's glass, how far it
     * drops to the belt when the window is open. */
    const makeMesh = () => {
      const parts = {};
      const bin = (part, glass) => {
        const p = parts[part] || (parts[part] = { op: { v: [], i: [], n: 0 }, gl: { v: [], i: [], n: 0 } });
        return glass ? p.gl : p.op;
      };
      const none = [0, 0, 0];
      const vert = (b, p, n, mat, drop) => {
        const d = drop || none;
        b.v.push(p[0], p[1], p[2], n[0], n[1], n[2], mat, d[0], d[1], d[2]);
        return b.n++;
      };
      const quad = (part, mat, a, b, c, d, n) => {        // flat, or a normal per corner
        const g = bin(part, mat === M.GLASS), f = n || unit(cross(sub(c, a), sub(d, b)));
        const i = [a, b, c, d].map((p, k) => vert(g, p, Array.isArray(f[0]) ? f[k] : f, mat));
        g.i.push(i[0], i[1], i[2], i[0], i[2], i[3]);
      };
      return { parts, bin, vert, quad };
    };

    const build = () => {
      const mesh = makeMesh(), { bin, vert, quad } = mesh;
      const cols = columns(), nC = cols.length, nR = R.mid + 1;
      const flat = (z, sd) => (sd < 0 ? -z : z);

      // Normals of the right half, from the faces round each point.
      const N = cols.map(() => Array.from({ length: nR }, () => [0, 0, 0]));
      const end = (i) => [i - 1, i, i + 1].some((k) => (cols[k] || cols[i]).kind !== "b");
      for (let i = 0; i < nC - 1; i++) {
        for (let j = end(i) && end(i + 1) ? 0 : R.lo; j < R.mid; j++) {
          if (j === 3) continue;
          const a = cols[i].p[j], b = cols[i + 1].p[j], c = cols[i + 1].p[j + 1], d = cols[i].p[j + 1];
          const f = cross(sub(c, a), sub(d, b));
          for (const [ii, jj] of [[i, j], [i + 1, j], [i + 1, j + 1], [i, j + 1]]) {
            const n = N[ii][jj];
            n[0] += f[0]; n[1] += f[1]; n[2] += f[2];
          }
        }
      }
      cols.forEach((c, i) => {
        // Ahead of the glass the band between belt and rail has no height:
        // its rows share one point, and so one normal.
        if (hypot(...sub(c.p[R.belt], c.p[R.edge])) < 1e-4) {
          const s = [0, 0, 0];
          for (let j = R.belt; j <= R.edge; j++) for (let k = 0; k < 3; k++) s[k] += N[i][j][k];
          for (let j = R.belt; j <= R.edge; j++) N[i][j] = s.slice();
        }
        // At the ends the side runs on into the underside of the bumper.
        if (c.kind !== "b") N[i][3] = N[i][R.lo] = [0, 1, 2].map((k) => N[i][3][k] + N[i][R.lo][k]);
        N[i][R.mid][2] = N[i][0][2] = 0;
        const out = [c.kind === "f" ? 1 : c.kind === "r" ? -1 : 0, c.kind === "b" ? 1 : 0, 0];
        for (let j = 0; j < nR; j++) N[i][j] = c.k === RINGS || hypot(...N[i][j]) < 1e-12 ? out : unit(N[i][j]);
      });

      // Normals eased along the length over a hand's width, so that a
      // reflection runs clean from panel to panel.
      const E = N.map((c) => c.slice());
      const run = new Float64Array(nC);
      for (let j = R.cl + 1; j < nR; j++) {
        const hand = j > R.edge ? .15 : .1;
        for (let i = 1; i < nC; i++) {
          const a = cols[i - 1].p[j], b = cols[i].p[j];
          run[i] = run[i - 1] + sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 + (b[2] - a[2]) ** 2);
        }
        for (let i = 0; i < nC; i++) {
          let x = 0, y = 0, z = 0;
          for (let q = i, up = -1; ; q += up) {
            const d = q >= 0 && q < nC ? (run[q] - run[i]) / hand : 9;
            if (d * d > 6) { if (up > 0) break; up = 1; q = i; continue; }
            const w = exp(-d * d) * (run[min(nC - 1, q + 1)] - run[max(0, q - 1)] + .004), n = N[q][j];
            x += n[0] * w; y += n[1] * w; z += n[2] * w;
          }
          E[i][j] = unit([x, y, z]);
        }
      }

      const info = (i, j, sd) => {
        if (i < 0 || i >= nC - 1) return null;
        const a = cols[i], b = cols[i + 1], kind = a.kind === b.kind ? a.kind : a.kind === "b" ? b.kind : a.kind;
        const k = kind === "b" ? 0 : min(a.k || 0, b.k || 0);
        return tag(kind, (a.x + b.x) / 2, k, j, sd);
      };
      const at = (i, j, s) => { const p = cols[i].p[j]; return [p[0], p[1], flat(p[2], s)]; };
      const nAt = (i, j, s) => { const n = E[i][j]; return [n[0], n[1], flat(n[2], s)]; };
      const THICK = { hood: .035, trunk: .05, fl: .06, fr: .06, rl: .06, rr: .06 };
      const seen = {}, front = [], rear = [];

      for (const s of [1, -1]) {
        const sd = s > 0 ? "r" : "l";
        for (let i = 0; i < nC - 1; i++) {
          for (let j = 0; j < R.mid; j++) {
            if (j === 3) continue;                            // the sill's lower edge, twice for a hard edge
            const [part, mat] = info(i, j, sd);
            const cell = [[i, j], [i + 1, j], [i + 1, j + 1], [i, j + 1]];
            const P = cell.map(([a, b]) => at(a, b, s));
            if (hypot(...cross(sub(P[2], P[0]), sub(P[3], P[1]))) < 1e-9) continue;
            const glass = mat === M.GLASS, g = bin(part, glass), thick = THICK[part];
            if (j < 3) {
              const q = s > 0 ? P : [P[1], P[0], P[3], P[2]];
              const soft = end(i) && end(i + 1) && cell.map(([a, b]) => [N[a][b][0], N[a][b][1], flat(N[a][b][2], s)]);
              quad(part, mat, ...q, soft && (s > 0 ? soft : [soft[1], soft[0], soft[3], soft[2]]));
              continue;
            }
            const ids = cell.map(([a, b], c) => {
              const key = `${part}${glass ? "g" : ""}|${mat}|${s}|${a}|${b}`;
              if (seen[key] == null) {
                const drop = glass && THICK[part] && part !== "trunk" ? sub(at(a, R.belt, s), P[c]) : null;
                seen[key] = vert(g, P[c], nAt(a, b, s), mat, drop);
              }
              return seen[key];
            });
            const o = s > 0 ? [0, 1, 2, 0, 2, 3] : [0, 2, 1, 0, 3, 2];
            o.forEach((k) => g.i.push(ids[k]));
            // The bright line over the side glass.
            const over = part === "body" && mat === M.PAINT && cols[i].kind === "b";
            if (over && j === R.wt && cols[i].x > -1.07 && cols[i + 1].x < 1.03) {
              const n = cell.map(([a, b]) => nAt(a, b, s)), up = (p, q) => along(p, sub(q, p), .24);
              const c = [P[0], P[1], up(P[1], P[2]), up(P[0], P[3])].map((p, k) => along(p, n[k], .003));
              const o = s > 0 ? [0, 1, 2, 3] : [1, 0, 3, 2];
              quad("body", M.SILVER, ...o.map((k) => c[k]), o.map((k) => n[[0, 1, 1, 0][k]]));
            }
            const near = cols[i].x > 1.6 ? front : cols[i + 1].x < -1.6 ? rear : null;
            if (near && s > 0) near.push([P, cell.map(([a, b]) => nAt(a, b, s)), part]);

            if (!thick || glass) continue;
            // The panel's inner face and its edge, the frame it closes on,
            // and the gap between the two.
            const nn = cell.map(([a, b]) => nAt(a, b, s)), I = P.map((p, k) => along(p, nn[k], -thick));
            const flip = nn.map((n) => [-n[0], -n[1], -n[2]]);
            if (s > 0) quad(part, M.INNER, I[3], I[2], I[1], I[0], [flip[3], flip[2], flip[1], flip[0]]);
            else quad(part, M.INNER, I[0], I[1], I[2], I[3], flip);
            [[0, 1, i, j - 1], [1, 2, i + 1, j], [2, 3, i, j + 1], [3, 0, i - 1, j]].forEach(([a, b, ni, nj]) => {
              if (nj >= R.mid) return;
              const other = info(ni, nj, sd);
              if (other && other[0] === part) return;
              quad(part, M.INNER, P[a], P[b], I[b], I[a]);
              const Q = P.map((p, k) => along(p, nn[k], -.07));
              quad("body", M.INNER, P[a], P[b], Q[b], Q[a]);
              if (other && other[1] === M.GLASS) return;
              const t = unit(cross(nn[a], sub(P[b], P[a]))), w = .0048, L = .0022;
              quad("body", M.GAP, along(along(P[a], t, -w), nn[a], L), along(along(P[b], t, -w), nn[b], L),
                along(along(P[b], t, w), nn[b], L), along(along(P[a], t, w), nn[a], L), nn[a]);
            });
          }
        }
      }

      /* Where a level line out of the car's middle meets its front or rear. */
      const hit = (cells, ox, y, a) => {
        const dx = cos(a), dz = sin(a);
        let best = null, far = 1e9;
        for (const [P, Nn, part] of cells) {
          const y0 = P[0][1], y1 = P[1][1], y2 = P[2][1], y3 = P[3][1];
          if ((y0 < y && y1 < y && y2 < y && y3 < y) || (y0 > y && y1 > y && y2 > y && y3 > y)) continue;
          for (let half = 1; half < 3; half++) {
            const A = P[0], B = P[half], C = P[half + 1];
            const ax = B[0] - A[0], ay = B[1] - A[1], az = B[2] - A[2];
            const bx = C[0] - A[0], by = C[1] - A[1], bz = C[2] - A[2];
            const hx = -dz * by, hy = dz * bx - dx * bz, hz = dx * by, det = ax * hx + ay * hy + az * hz;
            if (det > -1e-12 && det < 1e-12) continue;
            const f = 1 / det, qx = ox - A[0], qy = y - A[1], qz = -A[2];
            const u = f * (qx * hx + qy * hy + qz * hz);
            if (u < -1e-4 || u > 1.0001) continue;
            const rx = qy * az - qz * ay, ry = qz * ax - qx * az, rz = qx * ay - qy * ax, v = f * (dx * rx + dz * rz);
            if (v < -1e-4 || u + v > 1.0001) continue;
            const t = f * (bx * rx + by * ry + bz * rz);
            if (t < .05 || t > far) continue;
            const w = 1 - u - v, n = [0, 1, 2].map((k) => Nn[0][k] * w + Nn[half][k] * u + Nn[half + 1][k] * v);
            far = t;
            best = { p: [ox + dx * t, y, dz * t], n: unit(n), part };
          }
        }
        return best;
      };
      /* A band laid on the front or the rear: from angle a0 to a1 round the
       * middle, between two heights that may change along it, on both sides. */
      const band = (cells, ox, turn, a0, a1, steps, lo, hi, mat, lift, rows = 2, split = null) => {
        const pts = [];
        for (let i = 0; i <= steps; i++) {
          const t = i / steps, a = mix(a0, a1, t), col = [];
          for (let r = 0; r <= rows; r++) {
            col.push(hit(cells, ox, mix(lo(t), hi(t), r / rows), turn > 0 ? a : PI - a));
          }
          pts.push(col);
        }
        for (const s of [1, -1]) {
          const m = (h) => [along(h.p, h.n, lift), h.n].map((v) => [v[0], v[1], v[2] * s]);
          for (let i = 0; i < steps; i++) {
            for (let r = 0; r < rows; r++) {
              const c = [pts[i][r], pts[i + 1][r], pts[i + 1][r + 1], pts[i][r + 1]];
              if (c.some((h) => !h)) continue;
              const part = split ? split(c) : "body", q = c.map(m);
              const o = (s > 0) === (turn > 0) ? [3, 2, 1, 0] : [0, 1, 2, 3];
              quad(part, mat, ...o.map((k) => q[k][0]), o.map((k) => q[k][1]));
            }
          }
        }
      };
      const deg = PI / 180;
      // Front lamps: a blade, pointed at the nose and tall at the fender,
      // with a line of light along its foot and two small lenses.
      const lampHi = (t) => .926 + .080 * pow(t, .75), lampLo = (t) => .912 + .006 * t + .078 * ramp(.80, 1, t);
      const line = (a0, a1, steps, y0, y1, mat, lift = .009) =>
        band(front, 1.3, 1, a0 * deg, a1 * deg, steps, y0, y1, mat, lift, 1);
      band(front, 1.3, 1, 21 * deg, 64 * deg, 20, lampLo, lampHi, M.LENS, .004, 4);
      line(22, 57, 14, (t) => lampLo(t * .82) + .004, (t) => lampLo(t * .82) + .013, M.HEAD);
      line(57, 63, 5, (t) => lampLo(.837 + .14 * t) + .003, (t) => lampLo(.837 + .14 * t) + .012, M.HEAD);
      line(38, 43, 2, () => .938, () => .956, M.HEAD);
      // The line of light across the nose, just under the hood's edge.
      line(0, 22, 8, () => .9135, () => .920, M.HEAD, .005);
      line(45, 50.5, 2, () => .940, () => .963, M.HEAD);
      line(53, 57.5, 3, () => .950, () => .968, M.BLINK);
      // Tail lamp: one black band across the car, thin in the middle and
      // tall at its ends, with a red line that parts round each end.
      const onGate = (c) => (c.every((h) => h.part === "trunk") ? "trunk" : "body");
      const tailHi = (t) => 1.066 - .012 * t - .03 * ramp(.88, 1, t);
      const tailLo = (t) => mix(1.018, .930, ramp(.40, .66, t)) + .07 * ramp(.88, 1, t);
      const tail = (a0, a1, steps, y0, y1, mat) =>
        band(rear, -1.3, -1, a0 * deg, a1 * deg, steps, y0, y1, mat, .008, 1, onGate);
      band(rear, -1.3, -1, 0, 61 * deg, 36, tailLo, tailHi, M.LENS, .005, 6, onGate);
      tail(0, 55, 24, (t) => tailHi(t * .9) - .02, (t) => tailHi(t * .9) - .009, M.TAIL);
      tail(36, 55, 10, (t) => tailLo(.59 + .31 * t) + .01, (t) => tailLo(.59 + .31 * t) + .021, M.TAIL);
      tail(54, 55.6, 1, () => .958, () => 1.038, M.TAIL);
      tail(44, 51, 4, () => .978, () => .992, M.BLINK);

      /* A small flat piece on the nose or the tail, by its corners seen from
       * outside, as [across to the viewer's right, height]. */
      const onFace = (dir, z, y, lift) => {
        let far = .97, h = null;
        const s = z < 0 ? -1 : 1;
        for (let i = 0; i < 3; i++) {
          const a = Math.atan2(z * s, far);
          h = hit(dir > 0 ? front : rear, 1.3 * dir, y, dir > 0 ? a : PI - a);
          if (!h) return null;
          far = Math.abs(h.p[0]) - 1.3;
        }
        const p = along(h.p, h.n, lift);
        return { p: [p[0], p[1], p[2] * s], n: [h.n[0], h.n[1], h.n[2] * s], part: h.part };
      };
      const plate = (dir, mat, corners, lift, tilt = [0, 0], part = null) => {
        const c = corners.map(([a, y]) => onFace(dir, dir > 0 ? -a : a, y, lift));
        if (c.some((q) => !q)) return;
        const n = c.map((q) => unit([q.n[0], q.n[1] + tilt[1], q.n[2] + tilt[0]]));
        quad(part || c[0].part, mat, c[0].p, c[1].p, c[2].p, c[3].p, n);
      };
      // The emblem on the nose: six tiles in a shield, three over three,
      // each leaning its own way so that they catch the light apart.
      const EY = .836, W3 = .029, H2 = .0235, gap = .0044;
      plate(1, M.BLACK, [[-.0905, EY - .0505], [.0905, EY - .0505], [.095, EY + .0505], [-.095, EY + .0505]], .003);
      for (let r = 0; r < 2; r++) {
        for (let c = -1; c < 2; c++) {
          const x = (e, y) => [(c * 2 + e) * (W3 + (y - EY) * .016) - e * gap, y];
          const y0 = EY + (r ? gap : -H2 * 2 + .001), y1 = EY + (r ? H2 * 2 - .001 : -gap);
          const light = r ? c < 1 : c > 0, tile = [x(-1, y0), x(1, y0), x(1, y1), x(-1, y1)];
          plate(1, light ? M.SILVER : M.STEEL, tile, .006, [0, r ? .10 : -.08]);
        }
      }
      // The name under the tail lamp, five letters in strokes.
      const LETTERS = {
        G: [[0, 1, 1, 1], [0, 0, 0, 1], [0, 0, 1, 0], [1, 0, 1, .5], [.55, .5, 1, .5]],
        E: [[0, 1, 1, 1], [0, 0, 0, 1], [0, 0, 1, 0], [0, .5, .9, .5]],
        L: [[0, 0, 0, 1], [0, 0, 1, 0]],
        Y: [[0, 1, .5, .5], [1, 1, .5, .5], [.5, 0, .5, .5]],
      };
      [..."GEELY"].forEach((ch, i) => {
        const at = (i - 2) * .098 - .026, w = .052, hh = .034, y0 = .966, th = .0034;
        LETTERS[ch].forEach(([ax, ay, bx, by]) => {
          const A = [at + ax * w, y0 + ay * hh], B = [at + bx * w, y0 + by * hh];
          const l = hypot(B[0] - A[0], B[1] - A[1]) || 1, u = [(B[0] - A[0]) / l * th, (B[1] - A[1]) / l * th];
          const v = [-u[1], u[0]], by4 = (p, e, k) => [p[0] + u[0] * e + v[0] * k, p[1] + u[1] * e + v[1] * k];
          plate(-1, M.SILVER, [by4(A, -1, -1), by4(B, 1, -1), by4(B, 1, 1), by4(A, -1, 1)], .004, [0, .1], "trunk");
        });
      });

      // Door handles, set flush.
      const patch = (part, mat, x0, x1, y0, y1, lift, s, nx = 4) => {
        for (let i = 0; i < nx; i++) {
          const a = mix(x0, x1, i / nx), b = mix(x0, x1, (i + 1) / nx);
          const c = [[a, y0], [b, y0], [b, y1], [a, y1]].map(([x, y]) => onSide(x, y, lift, s));
          const o = s > 0 ? [0, 1, 2, 3] : [1, 0, 3, 2];
          quad(part, mat, ...o.map((q) => c[q][0]), o.map((q) => c[q][1]));
        }
      };
      for (const s of [1, -1]) {
        const sd = s > 0 ? "r" : "l";
        for (const [door, x0, x1, y] of [["f", -.18, .0, .972], ["r", -.965, -.785, .998]]) {
          patch(door + sd, M.GAP, x0 - .004, x1 + .004, y - .0165, y + .0165, .003, s);
          patch(door + sd, M.PAINT, x0, x1, y - .0125, y + .0125, .0055, s);
        }
      }

      /* A rounded block: a box whose corners a power softens. */
      const blob = (part, mat, c, r, e = .35, tilt = 0, nu = 12, nv = 7) => {
        const g = bin(part, false), sp = (v, q) => Math.sign(v) * pow(Math.abs(v), q);
        const base = g.n, ct = cos(tilt), sn = sin(tilt);
        for (let j = 0; j <= nv; j++) {
          const b = -PI / 2 + PI * j / nv;
          for (let i = 0; i <= nu; i++) {
            const a = 2 * PI * i / nu, cb = (k) => sp(cos(b), k);
            const at = (k) => [cb(k) * sp(cos(a), k), sp(sin(b), k), cb(k) * sp(sin(a), k)];
            const q = at(e), m = unit(at(2 - e).map((v, k) => v / r[k])), x = q[0] * r[0], y = q[1] * r[1];
            vert(g, [c[0] + x * ct - y * sn, c[1] + x * sn + y * ct, c[2] + q[2] * r[2]],
              [m[0] * ct - m[1] * sn, m[0] * sn + m[1] * ct, m[2]], mat);
          }
        }
        weave(g, base, nv, nu);
      };

      // Inside: floor, load floor, seats, dash, and the bay under the hood.
      const floor = (y, x0, x1, z, mat) => quad("body", mat, [x0, y, z], [x1, y, z], [x1, y, -z], [x0, y, -z]);
      floor(.31, -1.02, 1.12, .84, M.INNER);
      floor(.7, -2.2, -.98, .74, M.INNER);
      floor(.6, 1.1, 2.12, .66, M.CLAD);
      quad("body", M.INNER, [1.1, .3, -.84], [1.1, 1.02, -.8], [1.1, 1.02, .8], [1.1, .3, .84]);
      blob("body", M.SEAT, [1.58, .69, 0], [.3, .09, .46], .22);
      for (const s of [1, -1]) {
        const own = s > 0 ? M.SEATR : M.SEATL;
        blob("body", own, [.14, .60, .37 * s], [.26, .09, .24], .45, .1);
        blob("body", own, [-.19, .95, .37 * s], [.075, .34, .235], .5, .24);
        blob("body", M.SEAT, [-.30, 1.36, .37 * s], [.045, .085, .13], .6, .2, 10, 6);
        blob("body", M.SEAT, [-1.13, .99, .36 * s], [.07, .33, .33], .45, .3);
        blob("body", M.SEAT, [-1.25, 1.38, .36 * s], [.04, .07, .12], .6, .2, 10, 6);
        // The post between the doors.
        const z0 = .84 * s, z1 = .86 * s, z2 = .67 * s;
        quad("body", M.INNER, [-.3, .3, z0], [-.17, .3, z0], [-.17, 1.05, z1], [-.3, 1.05, z1]);
        quad("body", M.INNER, [-.3, 1.05, z1], [-.17, 1.05, z1], [-.17, 1.57, z2], [-.3, 1.57, z2]);
      }
      blob("body", M.SEAT, [-.82, .62, 0], [.26, .1, .7], .3, .08);
      blob("body", M.INNER, [.86, 1.0, 0], [.26, .11, .76], .4, -.12);
      blob("body", M.BLACK, [.62, 1.12, 0], [.02, .09, .2], .3, .16, 10, 5);
      blob("body", M.BLACK, [-1.46, 1.612, 0], [.09, .03, .018], .8, -.1, 10, 5);

      // The height of the skin over the cabin, off its middle.
      const skin = (x, z) => {
        const P = section(x, false), e = P[R.edge], c = P[R.mid];
        return c[1] - (c[1] - e[1]) * pow(min(1, Math.abs(z) / e[0]), 2.3);
      };

      // The steering wheel, drawn on the left and moved across for a car
      // driven from the right.
      {
        const g = bin("steer", false), A = 20, B = 6, base = g.n, cl = cos(-.42), sl = sin(-.42);
        const at = (x, y, z) => [.60 + x * cl - y * sl, 1.03 + x * sl + y * cl, z - .37];
        for (let i = 0; i <= A; i++) {
          for (let q = 0; q <= B; q++) {
            const a = 2 * PI * i / A, b = 2 * PI * q / B, r = .165 + .016 * cos(b);
            const n = sub(at(.016 * sin(b), cos(b) * sin(a), cos(b) * cos(a)), at(0, 0, 0));
            vert(g, at(.016 * sin(b), r * sin(a) * .94, r * cos(a)), unit(n), M.STEER);
          }
        }
        weave(g, base, A, B);
        quad("steer", M.INNER, at(0, -.03, -.15), at(0, -.03, .15), at(0, .035, .15), at(0, .035, -.15));
        quad("steer", M.INNER, at(0, -.155, -.03), at(0, -.155, .03), at(0, 0, .03), at(0, 0, -.03));
      }

      // The shade under the roof glass: open, it draws back to its rear end.
      {
        const g = bin("shade", false), X = [.1, -.14, -.38, -.62, -.86, -1.08, -1.3], n = 8;
        const w = (x) => section(x, false)[R.edge][0] * .79;
        const p = (x, k) => { const z = w(x) * k; return [x, skin(x, z) - .03, z]; };
        const base = g.n;
        for (const x of X) {
          for (let q = 0; q <= n; q++) {
            const k = q / n * 2 - 1, a = p(x, k);
            vert(g, a, [0, 1, 0], M.SHADE, sub(p(-1.28, k), a));
          }
        }
        weave(g, base, X.length - 1, n);
      }

      // Air, drawn only while it blows: from the four vents over the front
      // seats; up the windscreen; and out of each open window.
      const air = (part, pts, rad) => tube(mesh, part, () => M.AIR, pts, () => rad, 5, 5, [.3, 1, .2]);
      for (const z of [-.6, -.2, .2, .6]) {
        air("air", [[.76, 1.07, z], [.52, 1.19, z * .98], [.22, 1.25, z * .92], [-.05, 1.2, z * .86],
          [-.24, 1.02, z * .82]], .013);
      }
      for (const z of [-.52, -.26, 0, .26, .52]) {
        air("melt", [.95, .82, .69, .56, .44, .33].map((x, i) => {
          const zz = z * (1 - i * .035) + (i % 2 ? .035 : -.035);
          return [x, skin(x, zz) + .022, zz];
        }), .010);
      }
      for (const [k, s, x0] of [["fl", -1, .30], ["fr", 1, .30], ["rl", -1, -.62], ["rr", 1, -.62]]) {
        for (const dx of [-.16, .12]) {
          const x = x0 + dx;
          air("out" + k, [[x + .06, 1.33, .48 * s], [x + .01, 1.36, .74 * s], [x - .1, 1.35, .96 * s],
            [x - .3, 1.38, 1.1 * s], [x - .56, 1.43, 1.13 * s]], .012);
        }
      }

      // The spoiler over the rear window.
      const sp = (t, up) => [mix(-1.695, -1.925, t), mix(1.556, 1.516, t) + (up ? .012 : -.016 - .014 * (1 - t)), 0];
      for (let i = -6; i < 6; i++) {
        const zz = [i, i + 1].map((v) => .66 * v / 6), dip = (z) => -.078 * pow(Math.abs(z) / .66, 2.3);
        const q = (t, z, up) => { const p = sp(t, up); return [p[0] + .055 * t * (z / .66) ** 2, p[1] + dip(z), z]; };
        quad("trunk", M.PAINT, q(1, zz[0], 1), q(1, zz[1], 1), q(0, zz[1], 1), q(0, zz[0], 1), [-.18, .984, 0]);
        quad("trunk", M.BLACK, q(0, zz[0], 0), q(0, zz[1], 0), q(1, zz[1], 0), q(1, zz[0], 0));
        quad("trunk", M.BLACK, q(1, zz[0], 0), q(1, zz[1], 0), q(1, zz[1], 1), q(1, zz[0], 1));
      }
      // Its black cheeks run down beside the glass.
      for (const s of [1, -1]) {
        const c = [[-1.905, 1.460, .642], [-2.03, 1.215, .705], [-1.90, 1.332, .712], [-1.755, 1.480, .680]]
          .map(([x, y, z]) => [x, y, z * s]);
        quad("trunk", M.BLACK, ...(s > 0 ? c : c.reverse()));
      }

      // Roof rails: a bright tube along each edge, down to the roof at its ends.
      for (const s of [1, -1]) {
        const X0 = .02, X1 = -1.57, n = 16, S = 6, g = bin("body", false), base = g.n;
        for (let i = 0; i <= n; i++) {
          const t = i / n, x = mix(X0, X1, t), sec = section(x, false)[R.q90 - 1];
          const lift = .034 * min(1, min(t, 1 - t) * 9);
          for (let q = 0; q <= S; q++) {
            const a = 2 * PI * q / S, nn = [0, sin(a), cos(a) * s];
            vert(g, [x, sec[1] + .004 + lift + .010 * sin(a), (sec[0] + .010 * cos(a)) * s], nn, M.SILVER);
          }
        }
        weave(g, base, n, S, s > 0);
      }

      // Mirrors, each a part of its own: they fold, and swing with the door.
      for (const s of [1, -1]) {
        const part = "m" + (s > 0 ? "r" : "l");
        blob(part, M.PAINT, [.80, 1.18, 1.02 * s], [.088, .066, .11], .55, 0, 14, 8);
        blob(part, M.BLACK, [.775, 1.177, 1.02 * s], [.07, .054, .096], .45, 0, 12, 6);
        blob(part, M.BLACK, [.80, 1.115, .93 * s], [.045, .018, .062], .6, 0, 10, 5);
      }

      wheel(mesh);
      return mesh;
    };

    /* One wheel about its own centre, the outside facing +z. */
    const wheel = ({ bin, vert, quad }) => {
      const g = bin("wheel", false), SEG = 36;
      const lathe = (prof, mats) => {
        const base = g.n, n = prof.length;
        const nrm = prof.map((p, i) => {
          const a = prof[max(0, i - 1)], b = prof[min(n - 1, i + 1)];
          return unit([-(b[1] - a[1]), b[0] - a[0], 0]);
        });
        for (let s = 0; s <= SEG; s++) {
          const a = 2 * PI * s / SEG, c = cos(a), d = sin(a);
          prof.forEach(([r, z], i) => vert(g, [r * c, r * d, z], [nrm[i][0] * c, nrm[i][0] * d, nrm[i][1]], mats[i]));
        }
        weave(g, base, SEG, n - 1);
      };
      const tread = [[.250, .1], [.276, .113], [.324, .118], [.357, .104], [WR, .074]];
      lathe([...tread.map(([r, z]) => [r, -z]), ...tread.reverse()], Array(10).fill(M.RUBBER));
      lathe([[.264, .107], [.260, .114], [.247, .110], [.240, .04], [.232, -.06]], Array(5).fill(M.DARKRIM));
      // The disc behind the spokes, and a dark back.
      const disc = (r, z, mat) => {
        const c = vert(g, [0, 0, z], [0, 0, 1], mat), f = g.n, round = (s) => 2 * PI * s / 24;
        for (let s = 0; s <= 24; s++) vert(g, [r * cos(round(s)), r * sin(round(s)), z], [0, 0, 1], mat);
        for (let s = 0; s < 24; s++) g.i.push(c, f + s, f + s + 1);
      };
      disc(.215, -.05, M.CLAD);
      disc(.165, -.005, M.DARKRIM);
      // Five blades that lean one way, a pinwheel: each a spoke that opens
      // out toward the rim, bright over black.
      disc(.242, .052, M.BLACK);
      const pt = (r, a, z) => [r * cos(a), r * sin(a), z];
      for (let s = 0; s < 5; s++) {
        const a = 2 * PI * s / 5 + PI / 2, q = PI / 180;
        const A = pt(.046, a - 14 * q, .086), B = pt(.244, a - 5 * q, .102), C = pt(.2465, a + 15 * q, .103);
        const D = pt(.244, a + 35 * q, .100), E = pt(.150, a + 11 * q, .094), F = pt(.05, a + 15 * q, .084);
        const G = pt(.243, a - 11 * q, .075), H = pt(.05, a - 24 * q, .072);
        quad("wheel", M.RIM, A, B, C, E);
        quad("wheel", M.RIM, C, D, E, E);
        quad("wheel", M.RIM, A, E, F, F);
        quad("wheel", M.DARKRIM, H, G, B, A);
        quad("wheel", M.DARKRIM, E, D, pt(.242, a + 40 * q, .075), pt(.148, a + 22 * q, .068));
      }
      lathe([[.058, .07], [.056, .094], [.04, .101], [.0005, .103]], [M.DARKRIM, M.RIM, M.RIM, M.RIM]);
    };

    /* The two triangles of every cell in a grid of vertices: `n` rows of `m`
     * cells from vertex `v` on, wound the other way if `flip`. */
    const weave = (g, v, n, m, flip) => {
      for (let i = 0; i < n; i++) {
        for (let q = 0; q < m; q++) {
          const a = v + i * (m + 1) + q, b = a + m + 1;
          g.i.push(...(flip ? [a, b + 1, b, a, a + 1, b + 1] : [a, b, b + 1, a, b + 1, a + 1]));
        }
      }
    };

    /* A soft tube along a smooth line through a few points; each vertex
     * knows how far along it is, for what moves down it. `mat` and `rad` are
     * asked at each point of the line; `u` is a direction off the line,
     * carried along it so that the tube never twists. */
    const tube = ({ bin, vert }, part, mat, pts, rad, S, per, u) => {
      const g = bin(part, false), path = [], first = g.n;
      for (let i = 0; i < pts.length - 1; i++) {
        const a = pts[max(0, i - 1)], b = pts[i], c = pts[i + 1], d = pts[min(pts.length - 1, i + 2)];
        for (let q = 0; q < per; q++) {
          const t = q / per, t2 = t * t, t3 = t2 * t;
          path.push([0, 1, 2].map((m) => .5 * (2 * b[m] + (c[m] - a[m]) * t
            + (2 * a[m] - 5 * b[m] + 4 * c[m] - d[m]) * t2 + (3 * b[m] - a[m] - 3 * c[m] + d[m]) * t3)));
        }
      }
      path.push(pts[pts.length - 1]);
      path.forEach((p, i) => {
        const t = unit(sub(path[min(path.length - 1, i + 1)], path[max(0, i - 1)]));
        u = unit(along(u, t, -(u[0] * t[0] + u[1] * t[1] + u[2] * t[2])));
        const v = cross(u, t);
        for (let q = 0; q <= S; q++) {
          const w = 2 * PI * q / S, n = [0, 1, 2].map((m) => u[m] * cos(w) + v[m] * sin(w));
          vert(g, along(p, n, rad(i)), n, mat(i), [i / (path.length - 1), 0, 0]);
        }
      });
      weave(g, first, path.length - 1, S);
    };

    /* The charge port is placed by `charge_port:`, so it is built on its own:
     * the flap, what is behind it, and the cable. */
    const PORTS = { fr: [.93, .94, 1], fl: [.93, .94, -1], rl: [-1.66, .985, -1], rr: [-1.66, .985, 1] };
    const buildPort = (where) => {
      const mesh = makeMesh(), { bin, vert, quad } = mesh;
      const [x0, y0, s] = PORTS[where] || PORTS.fr, r = .072;
      const on = (x, y, lift) => onSide(x, y, lift, s);
      // A point `q` from the port's middle, on a circle (e 2) or a rounded
      // square (e 4) round it.
      const ringAt = (a, q, e) => {
        const c = cos(a), d = sin(a), f = q * pow(Math.abs(c) ** e + Math.abs(d) ** e, -1 / e);
        return [x0 + c * f, y0 + d * f];
      };
      const plate = (part, mat, q, lift, e) => {
        const g = bin(part, false), n = 24, m = vert(g, ...on(x0, y0, lift), mat), f = g.n;
        for (const k of [.35, .7, 1]) {
          for (let i = 0; i <= n; i++) vert(g, ...on(...ringAt(2 * PI * i / n, q * k, e), lift), mat);
        }
        for (let i = 0; i < n; i++) g.i.push(m, ...(s > 0 ? [f + i, f + i + 1] : [f + i + 1, f + i]));
        weave(g, f, 2, n, s < 0);
      };
      const ring = (part, mat, q0, q1, lift, e) => {
        const n = 28;
        for (let i = 0; i < n; i++) {
          const a = 2 * PI * i / n, b = 2 * PI * (i + 1) / n, o = s > 0 ? [0, 1, 2, 3] : [3, 2, 1, 0];
          const c = [[a, q0], [a, q1], [b, q1], [b, q0]].map(([w, q]) => on(...ringAt(w, q, e), lift));
          quad(part, mat, ...o.map((k) => c[k][0]), o.map((k) => c[k][1]));
        }
      };
      ring("port", M.GAP, r, r + .009, .006, 4);
      plate("port", M.BLACK, r, .0055, 4);
      ring("port", M.PORT, .044, .053, .0085, 2);
      plate("port", M.CLAD, .036, .0085, 2);
      plate("flap", M.PAINT, r, .011, 4);
      // The plug, and the cable down to the ground and away behind.
      const z0 = on(x0, y0, .012)[0][2];
      const P = [[0, y0, 0], [.01, y0 - .005, .14], [.14, y0 - .2, .27], [.33, .21, .36], [.56, .03, .5],
        [.95, .022, .66], [1.5, .022, .68]].map(([x, y, z]) => [x0 - x, y, z0 + z * s]);
      tube(mesh, "cable", (i) => (i < 5 ? M.BLACK : M.CLAD), P, (i) => (i < 5 ? .034 : .017), 8, 6, [1, 0, 0]);
      mesh.at = { hinge: [x0 + r, y0, side(x0 + r, y0) * s], dot: on(x0, y0, .03), s };
      return mesh;
    };

    /* One vertex buffer and one index buffer for the lot: 32 bytes a vertex -
     * position, normal, colour and material, and the drop (or, on the cable,
     * how far along it a point is). */
    const pack = (meshes) => {
      let nv = 0, ni = 0;
      for (const m of meshes) {
        for (const p in m.parts) for (const k of ["op", "gl"]) { nv += m.parts[p][k].n; ni += m.parts[p][k].i.length; }
      }
      const buf = new ArrayBuffer(nv * 32), f = new Float32Array(buf), b = new Int8Array(buf), u = new Uint8Array(buf);
      const idx = new Uint16Array(ni), parts = {};
      let v = 0, i = 0;
      for (const m of meshes) {
        for (const name in m.parts) {
          const out = parts[name] || (parts[name] = {});
          for (const k of ["op", "gl"]) {
            const g = m.parts[name][k];
            if (!g.i.length) continue;
            const v0 = v, i0 = i;
            for (let q = 0, a = g.v; q < a.length; q += 10, v++) {
              const w = v * 8, z = v * 32, mat = a[q + 6], rgb = COLOR[mat];
              for (let k = 0; k < 3; k++) {
                f[w + k] = a[q + k];
                b[z + 12 + k] = Math.round(a[q + 3 + k] * 127);
                u[z + 16 + k] = rgb[k];
                f[w + 5 + k] = a[q + 7 + k];
              }
              u[z + 19] = mat;
            }
            for (const q of g.i) idx[i++] = q + v0;
            out[k] = [i0, i - i0];
          }
        }
      }
      return { buf, f, idx, parts };
    };

    // The whole car, with its charge port at the corner `where`.
    const make = (where) => {
      const port = buildPort(where);
      return { ...pack([build(), port]), port: port.at };
    };
    return { make, side, crown, AXF, AXR, WY, WZ };
  };

  // Making it sets up the curves; the model itself is built when asked for.
  const CAR3D = carMaker();

  /* The model for a car whose charge port is at the corner `where`, built
   * once and shared by every card on the page. Building it holds a thread
   * for a tenth of a second on a desk and for longer on a phone, so it is a
   * worker's thread, or, where there is none to be had, the page's own once
   * the browser is idle. */
  const MODELS = {};
  const modelFor = (where) => MODELS[where]
    || (MODELS[where] = inWorker(where).catch(() => idle().then(() => CAR3D.make(where))));
  // When the browser has a moment to spare, or half a second or so from now.
  const idle = () => new Promise((go) => {
    if (window.requestIdleCallback) window.requestIdleCallback(go, { timeout: 600 });
    else setTimeout(go, 60);
  });
  const inWorker = (where) => new Promise((done, fail) => {
    const text = `onmessage = (ev) => {
      const model = (${carMaker})().make(ev.data);
      postMessage(model, [model.buf, model.idx.buffer]);
    };`;
    const url = URL.createObjectURL(new Blob([text], { type: "text/javascript" }));
    const worker = new Worker(url);
    const over = (fn) => (ev) => {
      clearTimeout(late);
      worker.terminate();
      URL.revokeObjectURL(url);
      fn(ev && ev.data);
    };
    const late = setTimeout(over(fail), 10000);
    worker.onmessage = over(done);
    worker.onerror = over(fail);
    worker.postMessage(where);
  });

  /* The WebGL view of the car: a camera that turns round it, the parts at
   * their hinges, and nothing else - no knowledge of Home Assistant. It draws
   * only when asked: a frame follows a camera move, a part that is still
   * moving or a changed state, and then the next one is not requested, so a
   * card nobody touches costs nothing. */
  const M4 = {
    mul(a, b) {
      const o = new Float32Array(16);
      for (let c = 0; c < 4; c++) {
        for (let r = 0; r < 4; r++) {
          const k = c * 4;
          o[k + r] = a[r] * b[k] + a[4 + r] * b[k + 1] + a[8 + r] * b[k + 2] + a[12 + r] * b[k + 3];
        }
      }
      return o;
    },
    move: (x, y, z) => new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]),
    // A turn by `a` about the vertical (y) or the cross (z) axis through p.
    turn(axis, p, a) {
      const c = Math.cos(a), s = Math.sin(a), [x, y, z] = p;
      const m = axis === "y" ? [c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]
        : [c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
      return M4.mul(M4.mul(M4.move(x, y, z), new Float32Array(m)), M4.move(-x, -y, -z));
    },
    apply: (m, p) => [0, 1, 2, 3].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r]),
    spin: (m, n) => [0, 1, 2].map((r) => m[r] * n[0] + m[4 + r] * n[1] + m[8 + r] * n[2]),
  };

  /* A vertex: its position, normal, colour and material, and its drop (uDrop:
   * how far a window or the shade is down). A flat tire (uFlat) spreads where
   * it meets the ground. vT is how far along a tube the point is, vR marks
   * the tires, and vK the surfaces the fragment shader draws on or lights:
   * 1 nose, 2 stern, 3 rear quarter, 4 and 5 the front seats, 6 the wheel. */
  const CAR3D_VS = `
    attribute vec3 aP; attribute vec3 aN; attribute vec4 aC; attribute vec3 aD;
    uniform mat4 uVP, uW; uniform vec4 uM[25]; uniform vec3 uPaint; uniform float uDrop, uFlat;
    varying vec3 vP, vN, vC; varying vec4 vM; varying float vT, vR, vK;
    void main() {
      int m = int(aC.a * 255. + .5);
      vec4 w = uW * vec4(aP + aD * uDrop, 1.);
      float under = max(0., .004 - w.y) * uFlat;
      w.z += sign(aP.z) * sign(uW[2][2]) * under * 1.1;
      w.y += under;
      vP = w.xyz; vN = mat3(uW[0].xyz, uW[1].xyz, uW[2].xyz) * aN;
      vC = m == 0 || (m > 15 && m < 19) ? uPaint : pow(aC.rgb, vec3(2.2));
      vM = uM[m]; vT = aD.x; vR = m == 5 ? 1. : 0.;
      vK = m > 15 && m < 19 ? float(m) - 15. : m == 20 ? 4. : m == 21 ? 5. : m == 24 ? 6. : 0.;
      gl_Position = uVP * w;
    }`;
  // The drawing fades out at the top and the bottom of its window (uEdge).
  const CAR3D_HEAD = `
    #ifdef GL_FRAGMENT_PRECISION_HIGH
    precision highp float;
    #else
    precision mediump float;
    #endif
    uniform vec3 uEdge;
    float fade() {
      return smoothstep(0., uEdge.y, uEdge.x - gl_FragCoord.y) * smoothstep(0., uEdge.z, gl_FragCoord.y);
    }
  `;
  // vM is the material (uM): how mirror-like it is head on, how tight its
  // highlight, how metallic, and how much light it gives off itself.
  const CAR3D_FS = CAR3D_HEAD + `
    varying vec3 vP, vN, vC; varying vec4 vM; varying float vT, vR, vK;
    uniform vec3 uEye, uKey, uAcc, uSeatL, uSeatR, uSteer; uniform vec4 uTint, uCab, uAir;
    uniform vec2 uFlow; uniform float uPx, uHi, uGhost, uGlass;
    vec3 env(vec3 r) {
      float h = r.y;
      vec3 c = mix(vec3(.012, .014, .018), vec3(.075, .085, .10), smoothstep(-.6, -.02, h));
      c = mix(c, vec3(.95, 1.02, 1.12), smoothstep(-.07, .09, h));
      c = mix(c, vec3(.30, .36, .46), smoothstep(.05, .55, h));
      c = mix(c, vec3(.14, .17, .23), smoothstep(.55, 1., h));
      c += vec3(1.7, 1.78, 1.86) * smoothstep(.56, .92, h) * smoothstep(.75, .30, abs(r.z));
      c += vec3(2.1, 2.2, 2.35) * smoothstep(.24, .28, h) * smoothstep(.46, .41, h) * smoothstep(.40, .70, abs(r.z));
      return c;
    }
    float line(vec2 p, vec2 a, vec2 b) {
      vec2 q = p - a, e = b - a;
      return length(q - e * clamp(dot(q, e) / dot(e, e), 0., 1.));
    }
    float side(vec2 p, vec2 a, vec2 b) { vec2 e = normalize(b - a); return dot(p - a, vec2(e.y, -e.x)); }
    vec3 haze(vec3 r) {
      vec3 up = mix(vec3(.34, .38, .44), vec3(.66, .72, .80), smoothstep(.05, .85, r.y));
      return mix(vec3(.035, .04, .05), up, smoothstep(-.45, .35, r.y));
    }
    void main() {
      vec3 N = normalize(vN), V = normalize(uEye - vP);
      bool back = !gl_FrontFacing;
      if (back) N = -N;
      vec3 R = reflect(-V, N), base = vC, c;
      // Moving air: light only, brightest along its middle, in puffs that
      // run from its start to its end.
      if (uAir.a > 0.) {
        float puff = fract(vT * 1.6 - uFlow.x), mid = pow(abs(dot(N, V)), 1.5);
        puff = smoothstep(0., .35, puff) * smoothstep(1., .55, puff);
        mid *= (.22 + .9 * puff) * smoothstep(0., .12, vT) * smoothstep(1., .72, vT);
        gl_FragColor = vec4(uAir.rgb * uAir.a * mid, 0.) * fade();
        return;
      }
      vec4 mt = vM;
      // The nose and the stern below the lamps: painted above, trim below a
      // line, with the vents and the lip drawn in, sharp at any distance.
      if (vK > .5 && vK < 3.5) {
        float e = uPx * length(uEye - vP) * 1.2 + .001, z = abs(vP.z), y = vP.y, t, s = 0.;
        vec2 p = vec2(z, y), q;
        if (vK < 1.5) {
          // The chin; the intake, wider at its foot; the bracket round the
          // corner, a black line with a bright one in it; the slit behind it.
          t = smoothstep(e, -e, y - .372 - .02 * smoothstep(.60, .84, z));
          q = max(abs(vec2(z, y - .470)) - vec2(.42 - (y - .470) * .75, .053) + .018, 0.);
          t = max(t, smoothstep(e, -e, length(q) - .018));
          s = .30 * smoothstep(e, -e, abs(abs(y - .468) - .017) - .0022) * smoothstep(e, -e, z - .37);
          float d = min(min(line(p, vec2(.665, .822), vec2(.752, .824)), line(p, vec2(.752, .824), vec2(.812, .62))),
            min(line(p, vec2(.812, .62), vec2(.755, .455)),
              min(line(p, vec2(.755, .455), vec2(.575, .449)), line(p, vec2(.575, .449), vec2(.470, .508)))));
          t = max(t, smoothstep(e, -e, d - .0165));
          s = max(s, .55 * smoothstep(e, -e, d - .0022));
          d = max(abs(z - .702 - (y - .65) * .10) - .013 * smoothstep(.75, .61, y), abs(y - .655) - .086);
          t = max(t, smoothstep(e, -e, d));
        } else if (vK < 2.5) {
          // The diffuser with two blades in it, the plate, and the reflectors.
          t = smoothstep(e, -e, y - .492 + .10 * smoothstep(.62, .80, z));
          s = .16 * smoothstep(e, -e, max(abs(z - .43) - .21, abs(y - .437) - .017));
          q = max(abs(p - vec2(0., .588)) - vec2(.262, .052) + .008, 0.);
          float d = length(q) - .008;
          t = max(t, smoothstep(e, -e, d - .006));
          s = max(s, smoothstep(e, -e, d));
          s -= 2. * smoothstep(e, -e, max(abs(z - .60) - .15, abs(y - .645) - .0085));
          t = max(t, -s);
        } else {
          // The rear quarter window: inside six edges, its corners rounded,
          // black glass in a bright frame.
          p = vec2(-vP.x, y);
          float k = .075, d = 0., g;
          g = max(0., side(p, vec2(1.02, 1.168), vec2(1.38, 1.184)) + k); d += g * g * g * g;
          g = max(0., side(p, vec2(1.38, 1.184), vec2(1.565, 1.252)) + k); d += g * g * g * g;
          g = max(0., side(p, vec2(1.565, 1.252), vec2(1.645, 1.345)) + k); d += g * g * g * g;
          g = max(0., side(p, vec2(1.645, 1.345), vec2(1.34, 1.518)) + k); d += g * g * g * g;
          g = max(0., side(p, vec2(1.34, 1.518), vec2(1.02, 1.541)) + k); d += g * g * g * g;
          d = pow(d, .25) - k;
          t = smoothstep(e, -e, d);
          s = smoothstep(e, -e, abs(d - .006) - .0065) * step(1.062, p.x);
          if (t > .5) mt = vec4(.06, .95, 0., 0.);
          t = max(t, s);
        }
        base = mix(base, vec3(.017, .020, .025), t);
        if (s > 0.) base = mix(base, vec3(.50, .53, .57), min(s, 1.));
        if (s < 0.) base = mix(base, vec3(.42, .02, .025), min(-s, 1.));
        if (vK < 2.5) mt = mix(mt, vec4(.03, .10, 0., 0.), t);
        if (s != 0.) mt = mix(mt, vec4(.25, .6, .6, 0.), min(abs(s), 1.));
      }
      float nv = clamp(dot(N, V), 0., 1.), f = mt.x + max(0., mt.y - mt.x) * pow(1. - nv, 5.);
      if (uGlass > .5) {
        vec3 g = env(R) * f * 1.15 + uCab.rgb * uCab.a * .16;
        float a = clamp(mix(.58, .88, pow(1. - nv, 2.)) + f * .4, 0., .97);
        // A pane with no reading is grey and striped, as the rest below.
        g = mix(g, vec3(.10) + .05 * step(.5, fract((vP.x + vP.z) * 11.)), uGhost * .85);
        a = mix(a, .93, uGhost);
        g = mix(g, uAcc * .40, uHi * .22) + uAcc * uHi * pow(1. - nv, 2.) * .35;
        g = pow(1. - exp(-(g + vC * a) * 1.55), vec3(1. / 2.2));
        gl_FragColor = vec4(g * a + env(R) * f * .12, a) * fade();
        return;
      }
      base = mix(base, uTint.rgb, uTint.a * vR);
      if (back) base = vec3(.022, .024, .028);
      float nl = max(dot(N, uKey), 0.), nh = max(dot(N, normalize(uKey + V)), 0.);
      float ao = mix(.34, 1., smoothstep(.02, .85, vP.y + N.y * .25));
      c = base * (haze(N) * .72 * ao + vec3(1., .98, .95) * nl * nl * 1.05 * ao) * (1. - mt.z * .45);
      c += base * mt.z * haze(R) * 1.05 * ao;
      c += vec3(1.) * pow(nh, 8. + mt.y * 220.) * mt.y * .55;
      if (!back) c += env(R) * f * mix(.35, 1., ao) * step(.02, mt.y);
      // The climate's glow on what is inside.
      float inside = step(mt.y, .02) * step(.01, mt.x) * step(abs(vP.z), .8);
      c += uCab.rgb * uCab.a * .22 * inside * smoothstep(.45, 1.2, vP.y);
      c += base * mt.w;
      if (vK > 3.5) c += vK < 4.5 ? uSeatL : vK < 5.5 ? uSeatR : uSteer;
      if (uFlow.y > 0.) c += uAcc * uFlow.y * (.15 + 1.5 * smoothstep(.72, 1., fract(uFlow.x + vT * 5.)));
      // A part with no reading is grey and striped, a picked one glows.
      float l = dot(c, vec3(.3, .6, .1));
      c = mix(c, vec3(l * .55 + .035) + .02 * step(.5, fract((vP.x + vP.y) * 11.)), uGhost * .85);
      c = mix(c, uAcc * (.25 + .75 * l), uHi * .26) + uAcc * uHi * pow(1. - nv, 2.5) * .7;
      c = pow(1. - exp(-c * 1.55), vec3(1. / 2.2));
      gl_FragColor = vec4(c, 1.) * fade();
    }`;
  /* The ground: the car's shadow, the ring that shows the battery, the light
   * of the lamps and the ripple of Find. */
  const GROUND_VS = `
    attribute vec2 aP; uniform mat4 uVP; varying vec2 vP;
    void main() { vP = aP * vec2(4.4, 3.1); gl_Position = uVP * vec4(vP.x, 0., vP.y, 1.); }`;
  const GROUND_FS = "#extension GL_OES_standard_derivatives : enable\n" + CAR3D_HEAD + `
    varying vec2 vP; uniform vec4 uRing, uFade; uniform vec3 uAcc, uTrack; uniform vec2 uBeam;
    float soft(vec2 p, vec2 b, float r) {
      vec2 q = abs(p) - b + r;
      return length(max(q, 0.)) + min(max(q.x, q.y), 0.) - r;
    }
    void main() {
      float s = soft(vP, vec2(2.28, .93), .55);
      float a = uFade.x * (.62 * smoothstep(.5, -.42, s) + .38 * smoothstep(.12, -.18, s));
      vec4 c = vec4(0., 0., 0., a);
      vec2 ax = vec2(2.56, 1.42), q = vP / ax;
      float e = length(q), d = (e - 1.) * e / max(length(vP / (ax * ax)), 1e-4);
      #ifdef GL_OES_standard_derivatives
      float w = max(fwidth(d), 1e-4);
      #else
      float w = .012;
      #endif
      float band = smoothstep(.024 + w, .024 - w * .3, abs(d));
      float t = fract(atan(q.y, -q.x) / 6.2831853 + .5);
      float lit = step(t, uRing.x) * step(0., uRing.x);
      vec4 r = mix(vec4(uTrack, 1.) * uFade.y, vec4(uAcc, 1.) * uRing.z, lit) * band;
      r += vec4(uAcc, .0) * uRing.y * lit * exp(-abs(d) * 9.) * .5 * (1. - band);
      c = r + c * (1. - r.a);
      if (uBeam.x > 0.) {
        float b = 0.;
        for (int i = 0; i < 2; i++) {
          vec2 h = vP - vec2(2.1, i == 0 ? .62 : -.62);
          b += smoothstep(0., .25, h.x) * smoothstep(2.2, .1, h.x) * smoothstep(.16 + h.x * .34, h.x * .1, abs(h.y));
        }
        c += vec4(1., .97, .88, .25) * b * .34 * uBeam.x;
      }
      if (uRing.w > 0.) {
        float z = abs(d - uRing.w * 1.3);
        c += vec4(uAcc, .4) * smoothstep(.07, 0., z) * (1. - uRing.w) * step(0., d);
      }
      float edge = smoothstep(4.4, 3.7, abs(vP.x)) * smoothstep(3.1, 2.5, abs(vP.y));
      gl_FragColor = c * edge * fade();
    }`;

  const D2R = Math.PI / 180;
  const PAINT = [.56, .60, .645];         // the car's, unless `color:` says otherwise
  const CORNERS = ["fl", "fr", "rl", "rr"];

  class Car3DView {
    constructor(onFrame) {
      this.onFrame = onFrame;
      // `gl` is the context once it can draw, `context` from the moment there is one.
      this.gl = this.context = null;
      this.canvas = document.createElement("canvas");
      this.canvas.setAttribute("aria-hidden", "true");
      // What moves: where each part is (now) and where it is going (goal),
      // 0 shut or off, 1 open or on.
      this.now = {}; this.goal = {};
      const moving = ["hood", "trunk", "roof", "fold", "flap", "cable", "lamp", "charge", "cab", "batt", "shade",
        "air", "melt", "steer", "seatl", "seatr"];
      for (const k of CORNERS) for (const p of ["d", "w", "low", "flat", "na"]) moving.push(p + k);
      moving.forEach((k) => { this.now[k] = this.goal[k] = 0; });
      // Parts with no reading, and how brightly each picked one glows.
      this.ghost = {}; this.hi = {}; this.hiGoal = {};
      // Pieces waiting for the car's answer, and the colours of what glows.
      this.wait = null; this.breeze = [.35, .7, 1]; this.glow = { l: [1, .3, .05], r: [1, .3, .05] };
      this.hasShade = false; this.right = false;
      this.paint = PAINT; this.cabin = [1, .5, .15];
      this.accent = [.18, .84, .64]; this.track = [.5, .53, .57]; this.dark = true;
      this.home = { yaw: -42 * D2R, pitch: 14 * D2R, zoom: 1, x: 0, y: .60, z: 0 };
      this.cam = { ...this.home }; this.to = { ...this.home };
      this.spin = [0, 0]; this.still = false;
      this.flashAt = this.rippleAt = this.flowUntil = -1e9;
      this.frames = 0; this.raf = 0; this.last = 0; this.shown = true; this.w = this.h = 0;
      this.fine = 1; this.gaps = []; this.steady = this.busy = this.over = false;
      this._tick = (t) => this._frame(t);
      /* The graphics memory can be taken away - a phone's, while another app
       * is in front - and is then given back; one that is not back in a while
       * is asked for anew (onLost). */
      this.canvas.addEventListener("webglcontextlost", (ev) => {
        ev.preventDefault();
        this.gl = null;
        if (!this.over) setTimeout(() => { if (!this.gl && !this.over && this.onLost) this.onLost(); }, 4000);
      });
      this.canvas.addEventListener("webglcontextrestored", () => {
        if (this.over) return;
        this.start(this.model).then(() => {
          this.owed = true;
          this.show(this.shown);
        }, () => { /* onLost asks for another */ });
      });
    }

    /* Sets the drawing up, and gives a promise of it, which fails where the
     * browser gives no WebGL. Linking the shaders takes a desk half a second
     * the first time, and asking for the outcome waits for it with the page
     * standing still - so a browser that can say when it is done
     * (KHR_parallel_shader_compile) is asked that instead, now and then. */
    start(model) {
      const gl = this.canvas.getContext("webgl", { alpha: true, antialias: true, depth: true, stencil: false,
        premultipliedAlpha: true, powerPreference: "low-power" });
      if (!gl) return Promise.reject(new Error("this browser gives no WebGL"));
      this.context = gl;
      this.model = model;
      const link = (vs, fs, attrs) => {
        const p = gl.createProgram();
        for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
          const s = gl.createShader(type);
          gl.shaderSource(s, src); gl.compileShader(s); gl.attachShader(p, s);
        }
        attrs.forEach((a, i) => gl.bindAttribLocation(p, i, a));
        gl.linkProgram(p);
        return p;
      };
      const linked = (p) => {
        if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
          const why = gl.getAttachedShaders(p).map((s) => gl.getShaderInfoLog(s)).join(" ");
          throw new Error(`3D view: ${why || gl.getProgramInfoLog(p)}`);
        }
        const u = {};
        for (let i = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS) - 1; i >= 0; i--) {
          const name = gl.getActiveUniform(p, i).name.replace("[0]", "");
          u[name] = gl.getUniformLocation(p, name);
        }
        return { p, u };
      };
      gl.getExtension("OES_standard_derivatives");
      const programs = [link(CAR3D_VS, CAR3D_FS, ["aP", "aN", "aC", "aD"]), link(GROUND_VS, GROUND_FS, ["aP"])];
      const buffer = (type, data) => {
        const b = gl.createBuffer();
        gl.bindBuffer(type, b);
        gl.bufferData(type, data, gl.STATIC_DRAW);
        return b;
      };
      this.vbo = buffer(gl.ARRAY_BUFFER, this.model.buf);
      this.quad = buffer(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]));
      this.ibo = buffer(gl.ELEMENT_ARRAY_BUFFER, this.model.idx);
      gl.clearColor(0, 0, 0, 0);
      gl.enable(gl.DEPTH_TEST);
      const says = gl.getExtension("KHR_parallel_shader_compile");
      return new Promise((done, fail) => {
        const look = () => {
          if (this.over || gl.isContextLost()) { fail(new Error("let go before it could draw")); return; }
          if (says && !programs.every((p) => gl.getProgramParameter(p, says.COMPLETION_STATUS_KHR))) {
            setTimeout(look, 30);
            return;
          }
          try { [this.carP, this.groundP] = programs.map(linked); } catch (err) { fail(err); return; }
          this.gl = gl;
          done();
        };
        look();
      });
    }

    /* Lets the graphics memory go. Browsers keep a few contexts per page and
     * drop the oldest, so a card off the page must not hold one. */
    stop() {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
      this.over = true;
      const lose = this.context && this.context.getExtension("WEBGL_lose_context");
      this.gl = this.context = null;
      if (lose) lose.loseContext();
    }

    resize(w, h) {
      if (!w || !h) return;
      const moved = this.w !== w || this.h !== h;
      this.w = w; this.h = h;
      if (!this._size() && !moved) return;
      // A new size clears the canvas: drawn again before it is shown, or
      // when it next is.
      if (this.gl && this.shown) this.draw(); else this.owed = true;
    }

    /* The canvas's points: the screen's, but no more than two to a CSS pixel
     * and 1.7 million in all, and fewer while things move on a slow chip
     * (_pace). True if they changed. */
    _size() {
      const most = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(1.7e6 / (this.w * this.h)));
      const k = most * (this.busy ? this.fine : 1), w = Math.round(this.w * k), h = Math.round(this.h * k);
      if (this.canvas.width === w && this.canvas.height === h) return false;
      this.canvas.width = w; this.canvas.height = h;
      return true;
    }

    /* A slow graphics chip is given fewer points while things move, two
     * thirds of them each way and then half, and all of them at rest: smooth
     * in motion, sharp when still. The shortest of ten gaps between frames
     * tells: a busy page makes one frame late, a slow chip makes every one.
     * If half the points are no quicker, they are not what holds it back - a
     * phone saving its battery shows thirty frames a second - and it goes
     * back to all of them. */
    _pace(gap) {
      if (this.steady || this.gaps.push(gap) < 10) return;
      const best = Math.min(...this.gaps);
      this.gaps = [];
      if (best < 24) return;
      if (this.fine === 1) { this.first = best; this.fine = .66; }
      else if (this.fine > .5) this.fine = .5;
      else if (best > this.first * .85) { this.fine = 1; this.steady = true; }
    }

    request() {
      if (this.raf || !this.gl || !this.w) return;
      if (!this.shown || document.hidden) { this.owed = true; return; }
      this.raf = requestAnimationFrame(this._tick);
    }

    show(on) {
      this.shown = on;
      if (on && this.owed) { this.owed = false; this.request(); }
      if (!on && this.raf) { cancelAnimationFrame(this.raf); this.raf = 0; this.last = 0; this.owed = true; }
    }

    /* New positions for the parts; `jump` puts them there at once. */
    set(goal, jump) {
      let moved = false;
      for (const k in goal) {
        if (this.goal[k] !== goal[k]) { this.goal[k] = goal[k]; moved = true; }
        if ((jump || this.still) && this.now[k] !== goal[k]) { this.now[k] = goal[k]; moved = true; }
      }
      if (moved) this.request();
    }

    select(names) {
      this.hiGoal = {};
      names.forEach((n) => { this.hiGoal[n] = 1; });
      if (this.still) this.hi = { ...this.hiGoal };
      this.request();
    }

    look(to) {
      this.spin = [0, 0];
      // The short way round.
      const goal = { ...this.to, ...to };
      const full = Math.PI * 2;
      goal.yaw = this.cam.yaw + ((goal.yaw - this.cam.yaw) % full + full * 1.5) % full - full / 2;
      this.to = goal;
      if (this.still) this.cam = { ...goal };
      this.request();
    }

    turn(dx, dy) {
      const k = Math.PI / Math.max(260, Math.min(this.w, 560));
      this.cam.yaw += dx * k; this.cam.pitch = this._pitch(this.cam.pitch + dy * k * .8);
      this.to = { ...this.cam };
      this.request();
    }

    _pitch(p) { return Math.max(2.5 * D2R, Math.min(82 * D2R, p)); }

    /* Closer or further, toward what is under the pointer (px, py from the
     * middle of the view, -1 to 1). Back out, the car comes to the middle. */
    zoom(by, px = 0, py = 0, ease = false) {
      const c = ease ? this.to : this.cam, z = Math.max(.7, Math.min(4.2, c.zoom * by)), real = z / c.zoom;
      const [rx, ry, rz, ux, uy, uz] = this._axes(c), reach = this._dist(c) * this._tan();
      const k = (1 - 1 / real), sx = px * reach * (this.w / this.h) * k, sy = -py * reach * k;
      const next = { ...c, zoom: z, x: c.x + rx * sx + ux * sy, y: c.y + ry * sx + uy * sy };
      next.z = c.z + rz * sx + uz * sy;
      this._keepIn(next);
      this.to = next;
      if (!ease || this.still) this.cam = { ...next };
      this.request();
    }

    pan(dx, dy) {
      const c = this.cam, [rx, ry, rz, ux, uy, uz] = this._axes(c), k = 2 * this._dist(c) * this._tan() / this.h;
      const next = { ...c, x: c.x - (rx * dx - ux * dy) * k, y: c.y - (ry * dx - uy * dy) * k };
      next.z = c.z - (rz * dx - uz * dy) * k;
      this._keepIn(next);
      this.cam = next; this.to = { ...next };
      this.request();
    }

    _keepIn(c) {
      const t = Math.max(0, Math.min(1, (c.zoom - 1) / .5)), h = this.home;
      c.x = h.x + Math.max(-2.1, Math.min(2.1, c.x - h.x)) * t;
      c.y = h.y + Math.max(-.5, Math.min(.7, c.y - h.y)) * t;
      c.z = h.z + Math.max(-.9, Math.min(.9, c.z - h.z)) * t;
    }

    _tan() { return Math.tan(12.5 * D2R); }

    // The car stands a little left of the middle, clear of the zoom buttons.
    _aside() { return 30 / this.w; }

    // Far enough for the whole car at zoom 1, whatever the view's shape.
    _dist(c) { return (Math.max(2.60 / (this.w / this.h), 1.42) / this._tan() + .5) / c.zoom; }

    _axes(c) {
      const sy = Math.sin(c.yaw), cy = Math.cos(c.yaw), sp = Math.sin(c.pitch), cp = Math.cos(c.pitch);
      return [sy, 0, -cy, -cy * sp, cp, -sy * sp, cy * cp, sp, sy * cp];      // right, up, back
    }

    _camera() {
      const c = this.cam, a = this._axes(c), d = this._dist(c);
      const eye = [c.x + a[6] * d, c.y + a[7] * d, c.z + a[8] * d];
      const dot = (i) => -(a[i] * eye[0] + a[i + 1] * eye[1] + a[i + 2] * eye[2]);
      const view = new Float32Array([a[0], a[3], a[6], 0, a[1], a[4], a[7], 0, a[2], a[5], a[8], 0,
        dot(0), dot(3), dot(6), 1]);
      const near = Math.max(.25, d - 4.6), far = d + 7, f = 1 / this._tan();
      const proj = new Float32Array([f * this.h / this.w, 0, 0, 0, 0, f, 0, 0,
        this._aside(), 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0]);
      return { eye, vp: M4.mul(proj, view), axes: a, d };
    }

    /* Each part's place now, from how far it has moved. */
    _places() {
      const s = this.now, side = (k) => (k[1] === "r" ? 1 : -1), P = { body: null, port: null, cable: null };
      const { side: wide, AXF, AXR, WY, WZ } = CAR3D;
      for (const k of CORNERS) {
        const sd = side(k), x = k[0] === "f" ? .79 : -.235;
        P[k] = s["d" + k] ? M4.turn("y", [x, 0, (wide(x, .7) - .03) * sd], 64 * D2R * s["d" + k] * sd) : null;
        const w = M4.move(k[0] === "f" ? AXF : AXR, WY - .055 * s["flat" + k], WZ * sd);
        P["w" + k] = sd > 0 ? w : M4.mul(w, M4.turn("y", [0, 0, 0], Math.PI));
      }
      for (const [m, k, sd] of [["ml", "fl", -1], ["mr", "fr", 1]]) {
        const t = M4.turn("y", [.79, 0, .925 * sd], -66 * D2R * s.fold * sd);
        P[m] = P[k] ? M4.mul(P[k], t) : t;
      }
      P.hood = s.hood ? M4.turn("z", [1.1, 1.165, 0], 48 * D2R * s.hood) : null;
      P.trunk = s.trunk ? M4.turn("z", [-1.68, 1.552, 0], -68 * D2R * s.trunk) : null;
      P.roof = s.roof ? M4.move(-.56 * s.roof, .022 * Math.min(1, s.roof * 6), 0) : null;
      const at = this.model.port;
      P.flap = s.flap ? M4.turn("y", at.hinge, 112 * D2R * s.flap * at.s) : null;
      P.steer = this.right ? M4.move(0, 0, .74) : null;
      return P;
    }

    _step(dt) {
      let busy = false;
      const ease = (a, b, tau, eps) => {
        const n = a + (b - a) * (1 - Math.exp(-dt / tau));
        if (Math.abs(b - n) < eps) return b;
        busy = true;
        return n;
      };
      for (const k in this.goal) {
        const slow = /^(d..|hood|trunk|roof)$/.test(k) ? .26 : .18;
        if (this.now[k] !== this.goal[k]) this.now[k] = ease(this.now[k], this.goal[k], slow, .002);
      }
      for (const k of new Set([...Object.keys(this.hi), ...Object.keys(this.hiGoal)])) {
        const v = ease(this.hi[k] || 0, this.hiGoal[k] || 0, .09, .01);
        if (v) this.hi[k] = v; else delete this.hi[k];
      }
      if (Math.abs(this.spin[0]) + Math.abs(this.spin[1]) > 6) {
        busy = true;
        this.turn(this.spin[0] * dt, this.spin[1] * dt);
        const k = Math.exp(-dt / .22);
        this.spin = [this.spin[0] * k, this.spin[1] * k];
      } else {
        this.spin = [0, 0];
        for (const k in this.to) this.cam[k] = ease(this.cam[k], this.to[k], .17, .0008);
      }
      return busy;
    }

    _frame(t) {
      this.raf = 0;
      if (!this.gl) return;
      const gap = this.last ? t - this.last : 0;
      this.busy = this._step(gap ? Math.min(.1, gap / 1000) : 1 / 60) || this._alive();
      if (gap) this._pace(gap); else this.gaps = [];
      this._size();
      this.draw();
      this.last = this.busy ? t : 0;
      if (this.busy) this.request();
    }

    // Is something on show that moves by itself: lamps that flash, a ripple,
    // a part waiting for the car, or what flows?
    _alive() {
      if (this.still) return false;
      const now = performance.now(), s = this.now;
      if (now - this.flashAt < 1500 || now - this.rippleAt < 1700) return true;
      if (this.wait && now < this.wait.until) return true;
      const flows = ["charge", "air", "melt", "wfl", "wfr", "wrl", "wrr"];
      return now < this.flowUntil && flows.some((k) => s[k] > .01);
    }

    draw() {
      const { gl, model, now: s } = this;
      if (!gl || gl.isContextLost()) return;
      const { eye, vp, axes } = this._camera(), P = this._places();
      this.vp = vp; this.eye = eye; this.places = P;
      gl.viewport(0, 0, this.canvas.width, this.canvas.height);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      const clock = performance.now(), flash = clock - this.flashAt, flowing = clock < this.flowUntil && !this.still;
      const blink = flash < 1500 && flash % 500 < 280 ? 1 : 0;

      // The ground: shadow, battery ring, lamp light, and the Find ripple.
      let g = this.groundP;
      gl.useProgram(g.p);
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
      for (let i = 1; i < 4; i++) gl.disableVertexAttribArray(i);
      gl.uniformMatrix4fv(g.u.uVP, false, vp);
      const px = this.canvas.height / this.h, edge = [this.canvas.height, 28 * px, 14 * px];
      gl.uniform3fv(g.u.uEdge, edge);
      const pulse = flowing ? .6 + .4 * Math.sin(clock / 380) : .8;
      const rip = (clock - this.rippleAt) / 1700;
      gl.uniform4f(g.u.uRing, s.batt, s.charge * pulse, 1, rip > 0 && rip < 1 && !this.still ? rip : 0);
      gl.uniform4f(g.u.uFade, this.dark ? .62 : .42, this.dark ? .22 : .30, 0, 0);
      gl.uniform3fv(g.u.uAcc, this.ring || this.accent);
      gl.uniform3fv(g.u.uTrack, this.track);
      gl.uniform2f(g.u.uBeam, s.lamp * (this.dark ? 1 : .5), 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

      g = this.carP;
      const u = g.u;
      gl.useProgram(g.p);
      gl.disable(gl.BLEND); gl.depthMask(true);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.vbo);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.ibo);
      for (let i = 1; i < 4; i++) gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 32, 0);
      gl.vertexAttribPointer(1, 3, gl.BYTE, true, 32, 12);
      gl.vertexAttribPointer(2, 4, gl.UNSIGNED_BYTE, true, 32, 16);
      gl.vertexAttribPointer(3, 3, gl.FLOAT, false, 32, 20);
      const lin = (c) => c.map((v) => Math.pow(v, 2.2));
      const acc = lin(this.accent);
      gl.uniformMatrix4fv(u.uVP, false, vp);
      gl.uniform3fv(u.uEye, eye);
      gl.uniform3fv(u.uEdge, edge);
      gl.uniform1f(u.uPx, 2 * this._tan() / this.canvas.height);
      gl.uniform3fv(u.uPaint, lin(this.paint));
      // The key light comes over the viewer's left shoulder, wherever they stand.
      const key = [0, 1, 2].map((i) => axes[6 + i] * .62 - axes[i] * .55 + (i === 1 ? .9 : 0));
      const kl = Math.hypot(...key);
      gl.uniform3fv(u.uKey, key.map((v) => v / kl));
      const head = Math.max(s.lamp, blink) * 5 + .25, tail = Math.max(s.lamp * .8, blink) * 3.4 + .16;
      // Each material in the model's order (M): how mirror-like head on, how
      // tight the highlight, how metallic, and its own light.
      const paint = [.11, .97, .8, 0], glow = s.charge * 3 + s.cable * .6 + .05;
      gl.uniform4fv(u.uM, new Float32Array([
        paint, [.03, .10, 0, 0], [.06, .8, 0, 0], [.02, 0, 0, 0],                 // paint, trim, gloss black, cabin
        [.02, 0, 0, 0], [.03, .12, 0, 0], [.35, .6, .7, 0], [.1, .3, .3, 0],      // seat, rubber, rim, dark rim
        [.05, .5, 0, head], [.06, .6, 0, tail], [.06, .5, 0, blink * 3 + .02],    // head, tail, blinker
        [.045, .55, 0, 0], [.05, .3, 0, glow], [0, 0, 0, 0], [.05, 1, 0, 0],      // lens, port ring, gap, glass
        [.28, .6, .6, 0], paint, paint, paint, [.16, .6, .6, 0],                  // trim, nose, stern, side, steel
        [.02, 0, 0, 0], [.02, 0, 0, 0], [0, 0, 0, 0], [.02, 0, 0, 0],             // front seats, air, shade
        [.03, .15, 0, 0],                                                         // steering wheel
      ].flat()));
      const cab = this.cabin;
      gl.uniform4f(u.uCab, cab[0], cab[1], cab[2], s.cab);

      const lit = (c, k) => [c[0] * k, c[1] * k, c[2] * k];
      gl.uniform3fv(u.uSeatL, lit(this.glow.l, s.seatl * .55));
      gl.uniform3fv(u.uSeatR, lit(this.glow.r, s.seatr * .55));
      gl.uniform3fv(u.uSteer, [s.steer * .75, s.steer * .22, s.steer * .03]);
      gl.uniform4f(u.uAir, 0, 0, 0, 0);
      // A piece the car has been told about breathes until it answers.
      const w = this.wait;
      const ask = !w ? 0 : clock >= w.until ? .3 : this.still ? .5 : .42 + .38 * Math.sin((clock - w.from) / 190);
      const eyeMat = M4.move(0, 0, 0);
      const put = (name, kind, at) => {
        const range = model.parts[name] && model.parts[name][kind];
        if (!range) return;
        gl.uniformMatrix4fv(u.uW, false, P[at] || eyeMat);
        const c = name === "wheel" ? at.slice(1) : "";
        const flat = c ? s["flat" + c] : 0, low = c ? s["low" + c] : 0, na = c ? s["na" + c] : 0;
        // A picked part glows in the accent, but a bad tire keeps its
        // warning and a warm or cool cabin its own colour.
        const bad = flat > .01 ? [.85, .05, .06] : low > .01 ? [.85, .40, .05] : null;
        const who = at === "body" ? (kind === "gl" ? "cabin" : "") : at;
        gl.uniform3fv(u.uAcc, bad || (who === "cabin" && s.cab > .1 ? this.cabin : acc));
        gl.uniform1f(u.uHi, Math.max(this.hi[who] || 0, w && w.parts.includes(who) ? ask : 0));
        const pane = kind === "gl" && CORNERS.includes(name);
        gl.uniform1f(u.uGhost, this.ghost[at] || (pane && this.ghost["g" + name]) ? 1 : 0);
        gl.uniform1f(u.uFlat, c ? 1 : 0);
        if (flat > .01) gl.uniform4f(u.uTint, .85, .03, .04, flat * .75);
        else if (low > .01) gl.uniform4f(u.uTint, .85, .38, .04, low * .62);
        else gl.uniform4f(u.uTint, .32, .34, .37, na * .6);
        gl.uniform1f(u.uDrop, pane ? s["w" + name] : name === "shade" ? s.shade : 0);
        gl.uniform2f(u.uFlow, flowing ? 1 - clock / 900 % 1 : .2, name === "cable" ? s.charge * .9 : 0);
        gl.drawElements(gl.TRIANGLES, range[1], gl.UNSIGNED_SHORT, range[0] * 2);
      };
      gl.uniform1f(u.uGlass, 0);
      const solid = ["body", "fl", "fr", "rl", "rr", "hood", "trunk", "ml", "mr", "port", "flap", "steer"];
      if (this.hasShade && s.shade < .995) solid.push("shade");
      if (s.cable > .5) solid.push("cable");
      solid.forEach((n) => put(n, "op", n));
      CORNERS.forEach((c) => put("wheel", "op", "w" + c));

      gl.enable(gl.BLEND); gl.depthMask(false);
      gl.uniform1f(u.uGlass, 1);
      const mid = { fl: [.3, 1.3, -.8], fr: [.3, 1.3, .8], rl: [-.6, 1.3, -.8], rr: [-.6, 1.3, .8],
        roof: [-.2, 1.65, 0], trunk: [-1.9, 1.3, 0], body: [.65, 1.35, 0] };
      Object.keys(mid).map((n) => {
        const p = P[n] ? M4.apply(P[n], mid[n]) : mid[n];
        return [n, Math.hypot(p[0] - eye[0], p[1] - eye[1], p[2] - eye[2])];
      }).sort((a, b) => b[1] - a[1]).forEach(([n]) => put(n, "gl", n));
      // The air last, as light over everything, only where it blows. (What
      // flows is timed by the fraction of a turn: the whole of a clock that
      // has run for weeks would leave a shader's float no room for it.)
      const drift = flowing ? clock / 1000 % 1 : .35, steady = flowing ? 1 : .55;
      const blow = (name, color, k) => {
        if (k < .01) return;
        const range = model.parts[name] && model.parts[name].op;
        if (!range) return;
        gl.uniformMatrix4fv(u.uW, false, eyeMat);
        gl.uniform4f(u.uAir, color[0], color[1], color[2], k * steady);
        gl.uniform2f(u.uFlow, drift, 0);
        gl.drawElements(gl.TRIANGLES, range[1], gl.UNSIGNED_SHORT, range[0] * 2);
      };
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.uniform1f(u.uGlass, 0); gl.uniform1f(u.uDrop, 0); gl.uniform1f(u.uFlat, 0);
      blow("air", this.breeze, s.air);
      blow("melt", [1, .42, .08], s.melt);
      const draught = s.air > .01 ? this.breeze : [.55, .75, .95];
      CORNERS.forEach((c) => blow("out" + c, draught, Math.min(1, s["w" + c] * 5) * .9));
      gl.uniform4f(u.uAir, 0, 0, 0, 0);
      gl.depthMask(true);
      this.frames++;
      if (this.onFrame) this.onFrame(this);
    }

    /* A point on a part, in CSS pixels from the view's corner, and whether
     * its side faces the viewer. */
    project(part, p, n) {
      const m = this.places && this.places[part], q = m ? M4.apply(m, p) : p, w = m ? M4.spin(m, n) : n;
      const c = M4.apply(this.vp, q), e = this.eye, d = [e[0] - q[0], e[1] - q[1], e[2] - q[2]];
      return { x: (c[0] / c[3] * .5 + .5) * this.w, y: (.5 - c[1] / c[3] * .5) * this.h,
        face: (d[0] * w[0] + d[1] * w[1] + d[2] * w[2]) / Math.hypot(...d) };
    }

    /* What is under a tap: the nearest triangle of any part along the line
     * from the eye. Asked once per tap, so it is worked out here rather than
     * read back from the graphics chip, which would stall it. */
    pick(x, y) {
      if (!this.places || !this.vp) return null;
      const a = this._axes(this.cam), t = this._tan();
      const nx = (x / this.w * 2 - 1 + this._aside()) * t * this.w / this.h, ny = (1 - y / this.h * 2) * t;
      const dir = [0, 1, 2].map((i) => a[i] * nx + a[3 + i] * ny - a[6 + i]);
      const { f, idx, parts } = this.model;
      let best = null;
      const test = (name, at) => {
        const m = this.places[at];
        // Each place is a turn and a move, so its inverse is the turn back.
        const inv = (v, w) => (m ? [0, 1, 2].map((c) => m[c * 4] * v[0] + m[c * 4 + 1] * v[1] + m[c * 4 + 2] * v[2]
          - (w ? m[c * 4] * m[12] + m[c * 4 + 1] * m[13] + m[c * 4 + 2] * m[14] : 0)) : v);
        const o = inv(this.eye, 1), d = inv(dir, 0);
        for (const kind of ["op", "gl"]) {
          const r = parts[name][kind];
          if (!r) continue;
          for (let i = r[0]; i < r[0] + r[1]; i += 3) {
            const A = idx[i] * 8, B = idx[i + 1] * 8, C = idx[i + 2] * 8;
            const ax = f[A], ay = f[A + 1], az = f[A + 2];
            const e1x = f[B] - ax, e1y = f[B + 1] - ay, e1z = f[B + 2] - az;
            const e2x = f[C] - ax, e2y = f[C + 1] - ay, e2z = f[C + 2] - az;
            const hx = d[1] * e2z - d[2] * e2y, hy = d[2] * e2x - d[0] * e2z, hz = d[0] * e2y - d[1] * e2x;
            const det = e1x * hx + e1y * hy + e1z * hz;
            if (det > -1e-9 && det < 1e-9) continue;
            const q = 1 / det, sx = o[0] - ax, sy = o[1] - ay, sz = o[2] - az;
            const uu = q * (sx * hx + sy * hy + sz * hz);
            if (uu < 0 || uu > 1) continue;
            const rx = sy * e1z - sz * e1y, ry = sz * e1x - sx * e1z, rz = sx * e1y - sy * e1x;
            const vv = q * (d[0] * rx + d[1] * ry + d[2] * rz);
            if (vv < 0 || uu + vv > 1) continue;
            const k = q * (e2x * rx + e2y * ry + e2z * rz);
            if (k > .01 && (!best || k < best.k)) {
              best = { k, part: at, glass: kind === "gl", p: [o[0] + d[0] * k, o[1] + d[1] * k, o[2] + d[2] * k] };
            }
          }
        }
      };
      for (const n in parts) {
        if (n === "wheel") CORNERS.forEach((c) => test("wheel", "w" + c));
        else if (n === "air" || n === "melt" || n.startsWith("out")) continue;       // light, not a piece
        else if (n === "shade" && (!this.hasShade || this.now.shade > .5)) continue;
        else if (n !== "cable" || this.now.cable > .5) test(n, n);
      }
      return best;
    }
  }

  /* ----------------------------------------------------------- card ----- */

  const DOORS = ["fl", "fr", "rl", "rr"], TIRES = ["tfl", "tfr", "trl", "trr"];
  const PARTS = [...DOORS, ...TIRES, "hood", "trunk", "roof", "port", "cabin", "lights"];
  // How long a press on the model is held before its actions open: a little
  // under the half second after which a phone's own long-press menu comes.
  const HOLD_MS = 460;
  // How long what flows - the charge along the cable, the air - keeps moving
  // after it starts or changes. Then it stands still: a car that charges
  // through the night must not keep a tablet drawing.
  const FLOW_MS = 9000;
  // A part a command was sent for breathes this long, and stays lit until
  // the car reports the change, ANSWER_MS at the most.
  const BREATHE_MS = 12000, ANSWER_MS = 45000;
  // The part a command is for, by its entity's suffix - the cabin, for every
  // other - and the pieces of the model that breathe for it, where they are
  // not the part itself.
  const FOR = {
    doors: "doors", all_windows: "windows", window_ventilation: "windows", sunroof: "roof", sunshade: "roof",
    unlock_trunk: "trunk", unlock_frunk: "hood", charging: "port", scheduled_charging: "port",
    scheduled_charging_start: "port", scheduled_charging_end: "port",
  };
  const PIECES = {
    doors: [...DOORS, "ml", "mr"], windows: DOORS, roof: ["roof", "shade"], port: ["port", "flap", "cable"],
  };
  // A question left alone closes.
  const ASK_MS = 12000;
  // What is drawn now is on the screen two frames from here: a page busy with
  // something else may take a second to get there, and a press made meanwhile
  // was meant for what was there before.
  const onceSeen = (then) => requestAnimationFrame(() => requestAnimationFrame(then));
  const HELD_ONCE = "geely-card-3d-held";

  /* Where each part's marker sits on the car - a point, the way it faces and
   * the piece it moves with - and where the camera goes when the part is
   * picked: turn and tilt in degrees, zoom, and what it looks at. `m` marks a
   * view given for the car's right and mirrored for a viewer on its left,
   * `both` a marker that keeps to the viewer's side. */
  const SPOTS = (() => {
    const { side, crown, AXF, AXR, WY, WZ } = CAR3D, out = {};
    for (const [k, s] of [["r", 1], ["l", -1]]) {
      const door = (x, y) => [x, y, (side(x, y) + .02) * s];
      out["f" + k] = { at: door(.3, .84), n: [.1, .2, s], on: "f" + k, cam: [66 * s, 13, 1.5, .25, .86, .45 * s] };
      out["r" + k] = { at: door(-.62, .87), n: [-.1, .2, s], on: "r" + k, cam: [110 * s, 13, 1.5, -.5, .86, .45 * s] };
      const tire = (x, cam) => ({ at: [x, WY, (WZ + .12) * s], n: [0, .1, s], on: "body", cam });
      out["tf" + k] = tire(AXF, [64 * s, 9, 2, 1.25, .5, .5 * s]);
      out["tr" + k] = tire(AXR, [112 * s, 9, 2, -1.2, .5, .5 * s]);
    }
    const over = (x) => [x, crown(x) + .01, 0];
    out.hood = { at: over(1.58), n: [.3, .95, 0], on: "hood", cam: [32, 27, 1.4, 1.15, .9, 0], m: 1 };
    out.trunk = { at: over(-1.92), n: [-.8, .6, 0], on: "trunk", cam: [146, 17, 1.35, -1.35, .95, 0], m: 1 };
    out.roof = { at: over(-.2), n: [0, 1, 0], on: "body", cam: [52, 45, 1.35, -.1, 1.2, 0], m: 1 };
    out.cabin = { at: over(.6), n: [.5, .86, 0], on: "body", cam: [36, 31, 1.6, .25, 1.1, 0], m: 1 };
    // On the lamp nearer the viewer, clear of the emblem.
    out.lights = { at: [2.02, .955, .74], n: [.8, .2, .56], on: "body", both: 1, cam: [24, 9, 1.6, 1.4, .78, 0], m: 1 };
    return out;
  })();

  /* Makes the card, out of the one from above and what else it shares with
   * the others (`kit`, from geely-card.js). */
  const install = (kit) => {
    const { GeelyCardTop, BASE_CSS, NOT_SENT, CONFIRM_GAP_MS, STR, ICONS } = kit;
    const { ACCENT, AMBER, ON_TEXT, WARN_TEXT, NUM, OK, UNIT, esc, icon } = kit;
    const BAD_TEXT = kit.BAD_TEXT || "#ff5a60";        // an older geely-card.js has none (see bdi)
    for (const lang in WORDS) Object.assign(STR[lang] || (STR[lang] = {}), WORDS[lang]);
    // A line in the direction of its own words, whatever the page's, as
    // geely-card.js has it. Of this file's own: a page still running an older
    // geely-card.js, open since before an update, hands over none.
    const bdi = (text) => `<bdi>${esc(text)}</bdi>`;
    // And a value that goes into a line of the card's words, in one piece
    // where they are read from the right, as _iso there. Its own as well.
    const RIGHT_TO_LEFT = new Set(["ar", "fa", "he", "ur"]);
    const iso = (card, value) => {
      const lang = card._lang(card._hass);
      return RIGHT_TO_LEFT.has(lang) && STR[lang] ? `\u2068${value}\u2069` : value;
    };
    ICONS.door = `<path d="M5 20v-9l5.2-6.5H19V20z"/><path d="M5.4 11.2H19M15.4 14.4h1.8"/>`;
    ICONS.lamp = `<path d="M11.2 6.4C7 6.4 4.8 9 4.8 12s2.2 5.6 6.4 5.6c.9-3.6.9-7.6 0-11.2z"/>
      <path d="M14.6 8.2l4.8-.9M15 12h4.8M14.6 15.8l4.8.9"/>`;
    ICONS.whole = `<path d="M4.6 12a7.4 7.4 0 1 1 2.3 5.4"/><path d="M4.3 18v-4.3h4.3"/>`;
    ICONS.more = `<path d="M7 10l5 5 5-5"/>`;

    const CSS = `
      .c3 { padding: 16px 16px 14px; }
      /* Where \`hide:\` leaves off what is above the car or under it, the
       * view goes to the card's edge. */
      .c3.topless { padding-top:0; }
      .c3.topless .view { margin-top:0; }
      .c3.bottomless { padding-bottom:0; }
      .c3.clear { background:none; border-color:transparent; }
      .c3.clear .view, .c3.clear .veil { background:none; }
      .c3 .head { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; }
      .c3 .who { min-width:0; }
      .c3 .title { font-size:15px; font-weight:600; display:flex; align-items:center; gap:8px; }
      .c3 .dot { width:6px; height:6px; border-radius:50%; background:${ACCENT}; flex:none; }
      .c3 .dot.off { background:${AMBER}; }
      .c3 .status { font-size:12.5px; color:var(--secondary-text-color); margin-top:3px; }
      .c3 .status.charging { color:${ON_TEXT}; }
      .c3 .status.warn { color:${WARN_TEXT}; }
      .c3 .status.danger { color:${BAD_TEXT}; }
      .c3 .lv { text-align:end; flex:none; }
      .c3 .lv .num { font-size:30px; }
      .c3 .lv .u { font-size:12px; color:var(--secondary-text-color); margin-inline-start:3px; letter-spacing:0; }
      .c3 .lv .micro { justify-content:flex-end; letter-spacing:.06em; margin-top:3px; font-size:11px; }
      .c3 .lv .micro:empty { display:none; }
      /* The view: a window as wide as the card, taller on a wide one. */
      .view { position:relative; margin:4px -16px 0; height:300px; height:clamp(236px, 68cqw, max(372px, 58vh));
        overflow:hidden; contain:layout paint; direction:ltr; touch-action:pan-y; cursor:grab; outline:none;
        user-select:none; -webkit-user-select:none; -webkit-touch-callout:none;
        background:radial-gradient(70% 58% at 50% 54%,
          color-mix(in srgb, var(--primary-text-color) 8%, transparent), transparent 74%); }
      .view.drag { cursor:grabbing; }
      .view:focus-visible { box-shadow:inset 0 0 0 2px ${ACCENT}; }
      .view canvas { position:absolute; inset:0; width:100%; height:100%; display:block; animation:c3in .35s; }
      @keyframes c3in { from { opacity:0; } }
      /* The markers: a dot on the part, its state above it. */
      .spots { position:absolute; inset:0; pointer-events:none; }
      .spot { position:absolute; left:0; top:0; width:0; height:0; padding:0; border:0; background:none;
        font:inherit; color:inherit; cursor:pointer; visibility:hidden; outline:none;
        -webkit-tap-highlight-color:transparent; }
      .spot::before { content:""; position:absolute; left:-22px; top:-22px; width:44px; height:44px;
        border-radius:50%; pointer-events:auto; }
      .spot i { position:absolute; left:-5px; top:-5px; width:10px; height:10px; border-radius:50%;
        background:#fff; border:2.5px solid #5c6672; box-shadow:0 0 0 1px rgba(0,0,0,.28), 0 1px 4px rgba(0,0,0,.4); }
      .spot span { position:absolute; bottom:11px; left:0; transform:translateX(-50%); pointer-events:auto;
        display:flex; align-items:center; gap:4px; white-space:nowrap; font-size:11.5px; font-weight:600;
        line-height:1; padding:5px 8px; border-radius:999px; font-variant-numeric:tabular-nums;
        color:var(--primary-text-color); box-shadow:0 1px 5px rgba(0,0,0,.22);
        background:color-mix(in srgb, var(--ha-card-background, var(--card-background-color, #fff)) 86%, transparent);
        border:1px solid color-mix(in srgb, var(--primary-text-color) 20%, transparent); }
      .spot span svg { width:11px; height:11px; stroke-width:2.4; opacity:.75; }
      .spot.bare span { visibility:hidden; }
      .spot.warn i { border-color:${AMBER}; }
      .spot.warn span { color:#241703; background:${AMBER}; border-color:transparent; }
      .spot.bad i { border-color:#ff4d55; }
      .spot.bad span { color:#fff; background:#d8333b; border-color:transparent; }
      .spot.good i { border-color:${ACCENT}; }
      .spot.good span { color:#04271d; background:${ACCENT}; border-color:transparent; }
      .spot.none i { background:transparent; border-style:dashed; border-color:#aab2bb; }
      .spot.none span { opacity:.85; }
      .spot.sel i { left:-7px; top:-7px; width:14px; height:14px;
        box-shadow:0 0 0 4px color-mix(in srgb, ${ACCENT} 45%, transparent); }
      .spot:focus-visible i { box-shadow:0 0 0 4px ${ACCENT}; }
      .zoom { position:absolute; right:10px; bottom:10px; display:flex; flex-direction:column; gap:6px; }
      .zoom button { width:40px; height:40px; border-radius:12px; display:grid; place-items:center; cursor:pointer;
        color:var(--primary-text-color); border:1px solid var(--divider-color, rgba(120,130,140,.25));
        background:color-mix(in srgb, var(--ha-card-background, var(--card-background-color, #fff)) 82%, transparent);
        -webkit-tap-highlight-color:transparent; }
      .zoom button:active { transform:scale(.94); }
      .zoom svg { width:18px; height:18px; }
      .hint { position:absolute; left:12px; bottom:12px; max-width:calc(100% - 78px); padding:7px 12px;
        border-radius:14px; font-size:12px; color:#fff; background:rgba(10,13,16,.78); opacity:0;
        transition:opacity .2s; pointer-events:none; }
      .hint.on { opacity:1; }
      .press { position:absolute; left:0; top:0; width:64px; height:64px; pointer-events:none; opacity:0; }
      .press circle { fill:none; stroke:${ACCENT}; stroke-width:5; stroke-linecap:round; stroke-dasharray:170;
        stroke-dashoffset:170; transform:rotate(-90deg); transform-origin:32px 32px; }
      .press.on { opacity:1; transition:opacity .1s linear .13s; }
      .press.on circle { stroke-dashoffset:0; transition:stroke-dashoffset .33s linear .13s; }
      /* A part's actions, over the view. */
      .veil { position:absolute; inset:0; display:flex; align-items:flex-end; justify-content:center; padding:10px;
        z-index:2; cursor:default; touch-action:manipulation;
        background:linear-gradient(transparent 20%, rgba(6,9,12,.42)); }
      .veil[hidden] { display:none; }
      .view.asks .zoom { visibility:hidden; }
      .sheet { width:100%; max-width:380px; max-height:100%; overflow-y:auto; padding:13px 14px 14px;
        border-radius:16px; outline:none; box-shadow:0 10px 30px rgba(0,0,0,.34);
        background:var(--ha-card-background, var(--card-background-color, #fff));
        border:1px solid var(--divider-color, rgba(120,130,140,.25)); }
      .sheet h4 { font-size:14.5px; font-weight:600; line-height:1.3; display:flex; gap:8px; align-items:baseline; }
      .sheet h4 i { font-style:normal; font-weight:500; font-size:13px; color:var(--secondary-text-color); }
      .sheet h4 i.warn { color:${WARN_TEXT}; }
      .sheet h4 i.bad { color:${BAD_TEXT}; }
      .sheet h4 i.good { color:${ON_TEXT}; }
      .sheet p { font-size:12.5px; line-height:1.4; color:var(--secondary-text-color); margin-top:4px; }
      .sheet .do { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:7px; margin-top:10px; }
      .sheet .yn { display:grid; grid-template-columns:1fr 1.4fr; gap:8px; margin-top:12px; }
      .sheet .top { display:flex; align-items:center; justify-content:space-between; gap:8px; }
      .sheet .top button { flex:none; width:44px; border:0; margin-block:-12px; margin-inline:0 -10px; }
      .sheet .top svg { transform:rotate(45deg); opacity:.75; }
      .sheet button { font:inherit; font-size:13px; font-weight:600; min-height:44px; padding:6px 10px;
        border-radius:12px; cursor:pointer; color:var(--primary-text-color); background:none; min-width:0;
        border:1px solid var(--divider-color, rgba(120,130,140,.3)); display:flex; align-items:center;
        justify-content:center; gap:7px; -webkit-tap-highlight-color:transparent; }
      .sheet .do button { justify-content:flex-start; text-align:start; }
      .sheet button svg { width:17px; height:17px; flex:none; }
      .sheet .yes { color:#04271d; background:${ACCENT}; border-color:transparent; }
      .sheet .yes.opens { color:#241703; background:${AMBER}; }
      .sheet .do .opens svg { color:${AMBER}; }
      .sheet button:disabled { opacity:.4; cursor:default; }
      .sheet button:focus-visible { outline:2px solid ${ACCENT}; outline-offset:2px; }
      .sheet .no { font-weight:500; }
      /* Every part's state at a glance, under the car. */
      .tiles { display:grid; grid-template-columns:repeat(4, minmax(0,1fr)); gap:6px; margin-top:10px; }
      .tiles[data-n="7"] .tile:last-child { grid-column:span 2; }
      .tile, .mate { font:inherit; color:var(--primary-text-color); background:none; border-radius:12px;
        border:1px solid var(--divider-color, rgba(120,130,140,.22)); cursor:pointer; text-align:start; min-width:0;
        -webkit-tap-highlight-color:transparent; }
      .tile { display:grid; grid-template-columns:16px minmax(0,1fr); column-gap:6px; row-gap:3px;
        align-items:center; padding:8px 9px; min-height:52px; }
      .tile svg { width:16px; height:16px; opacity:.75; }
      .tile span, .mate span { font-size:11.5px; color:var(--secondary-text-color); overflow:hidden; }
      .tile b { grid-column:1 / -1; font-size:13px; font-weight:600; font-variant-numeric:tabular-nums;
        overflow:hidden; }
      /* Words too long for their place take a second line. After it they are cut
       * short at their own end, not at the page's. */
      .tile span > bdi, .tile b > bdi, .mate span > bdi { display:-webkit-box; -webkit-box-orient:vertical;
        -webkit-line-clamp:2; width:fit-content; max-width:100%; overflow:hidden; text-overflow:ellipsis; }
      /* One word alone too long for a tile: they stand two to a row (_fitActions). */
      .tiles.pairs { grid-template-columns:repeat(2, minmax(0,1fr)); }
      .tile.warn b, .mate.warn b, .ph p.warn { color:${WARN_TEXT}; }
      .tile.bad b, .mate.bad b, .ph p.bad { color:${BAD_TEXT}; }
      .tile.good b, .ph p.good { color:${ON_TEXT}; }
      .tile.none b, .mate.none b { color:var(--secondary-text-color); }
      .tile.sel, .mate.sel { border-color:color-mix(in srgb, ${ACCENT} 70%, transparent);
        background:color-mix(in srgb, ${ACCENT} 13%, transparent); }
      .tile:focus-visible, .mate:focus-visible, .back:focus-visible, .more:focus-visible,
      .zoom button:focus-visible { outline:2px solid ${ACCENT}; outline-offset:1px; }
      @media (hover:hover) {
        .tile:hover, .mate:hover, .back:hover { border-color:color-mix(in srgb, currentColor 35%, transparent); }
      }
      .panel { margin-top:12px; }
      .panel .actions { display:grid; grid-template-columns:repeat(4, 1fr); gap:8px; }
      .more { font:inherit; font-size:12.5px; color:var(--secondary-text-color); background:none; border:0;
        width:100%; min-height:44px; margin:8px 0 -8px; padding:0 2px; display:flex; align-items:center; gap:8px;
        text-align:start; cursor:pointer; -webkit-tap-highlight-color:transparent; }
      .more span { flex:1; }
      .more.warn span { color:${WARN_TEXT}; }
      .more svg { width:15px; height:15px; opacity:.75; }
      .more[aria-expanded="true"] svg:last-child { transform:rotate(180deg); }
      .more + .grid { margin:4px 0 8px; }
      .ph { display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:10px; }
      .ph h3 { font-size:15px; font-weight:600; line-height:1.2; }
      .ph p { font-size:13px; color:var(--secondary-text-color); margin-top:2px; font-variant-numeric:tabular-nums; }
      .back { font:inherit; font-size:12px; color:var(--primary-text-color); background:none; border-radius:12px;
        border:1px solid var(--divider-color, rgba(120,130,140,.25)); padding:0 12px; min-height:40px; flex:none;
        display:flex; align-items:center; gap:7px; cursor:pointer; white-space:nowrap; }
      .back svg { width:15px; height:15px; }
      .note { font-size:12px; line-height:1.45; color:var(--secondary-text-color); margin:10px 0 0; }
      .mates { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:6px; margin-top:10px; }
      .mate { padding:9px 11px; display:flex; flex-direction:column; gap:3px; min-height:48px; }
      .mate b { font-size:13.5px; font-weight:600; font-variant-numeric:tabular-nums; }
      .c3 .cpair { flex:1; min-height:46px; }
      .c3 .cpair > span { flex:1; }
      .c3 .grid { display:grid; grid-template-columns:1fr 1fr; gap:2px 26px; margin-top:6px; }
      .c3 .grid.single { grid-template-columns:minmax(0,1fr); }
      .c3 .grid.single .row b { overflow:hidden; text-overflow:ellipsis; }
      .c3 .row { display:flex; justify-content:space-between; align-items:baseline; gap:8px; font-size:12.5px;
        padding:5px 0; color:var(--secondary-text-color); }
      .c3 .row span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
      .c3 .row b { font-weight:500; color:var(--primary-text-color); font-variant-numeric:tabular-nums;
        white-space:nowrap; }
      .c3 .row.accent b { color:${ON_TEXT}; }
      .c3 .row.warn b { color:${WARN_TEXT}; }
      .c3 .footer { display:flex; justify-content:space-between; margin-top:12px; }
      .c3 .footer .micro { letter-spacing:.1em; }
      @container (max-width: 380px) {
        .tiles { gap:5px; }
        .tile { padding:7px 6px; grid-template-columns:minmax(0,1fr); }
        .tile svg { display:none; }
        .tile span { font-size:11px; }
        .tile b { grid-column:auto; font-size:12px; letter-spacing:-.01em; }
        .c3 .grid { grid-template-columns:minmax(0,1fr); }
        .c3 .row b { overflow:hidden; text-overflow:ellipsis; }
      }
      /* The narrowest phones: the range's name gives way to the car's. */
      @container (max-width: 300px) {
        .c3 .lv { flex:0 1 auto; }
        .c3 .lv .micro { letter-spacing:0; text-align:end; }
      }
    `;

    class GeelyCar3D extends GeelyCardTop {
      constructor() {
        super();
        this._sel = null;       // the part the panel shows; null for the whole car
        this._shell3 = null;    // the card's frame, built once: the canvas lives in it
        this._view3 = null;     // the WebGL view, only while the card is on the page
        this._asked3 = null;    // the view on its way, until it can draw
        this._watch3 = null;    // follow the view's window: its size, and whether
        this._seen3 = false;    // ...it is in sight
        this._car3 = null;      // what the last drawing read
        this._tags = {};        // the markers on the car, by part
        this._tileKey = "";
        this._told3 = {};       // the entities that have given a reading
        this._whose3 = null;    // the car the model stands as, and the language
        this._look3 = "";       // ...and the options the frame was written for
        this._moved3 = false;   // a pointer that turned the car is not a tap
        this._swapped3 = -1e9;  // when what a tap in the panel put there was seen
        this._tap3 = null;      // ...and which tap that was
        this._more3 = false;    // the readings of no part, open or not
        this._sheet = null;     // the part whose actions are open, and what is being asked
        this._under = null;     // where the camera was before they opened
        this._wake3 = () => {
          if (document.hidden) return;
          if (this._view3) this._view3.show(this._seen3); else this._openView();
        };
      }

      getCardSize() { return 11; }

      connectedCallback() {
        super.connectedCallback();
        document.addEventListener("visibilitychange", this._wake3);
        if (this._shell3) this._sight3();
      }

      /* Off the page the graphics memory goes: browsers keep a few contexts
       * a page and drop the oldest. A card that is only moved - taken out
       * and put back before the next task - keeps its view. */
      disconnectedCallback() {
        super.disconnectedCallback();
        document.removeEventListener("visibilitychange", this._wake3);
        this._blind3();
        this._shut3();
        setTimeout(() => { if (!this.isConnected) this._closeView(); }, 0);
      }

      setConfig(config) {
        super.setConfig(config);
        this._moor3();
        this._tones3();
      }

      set hass(hass) {
        const { themes, devices } = hass || {};
        super.hass = hass;
        if (devices !== this._devs3) { this._devs3 = devices; this._moor3(); }
        if (themes === this._themes3) return;
        this._themes3 = themes;
        requestAnimationFrame(() => this._tones3());        // once the page wears it
      }

      // The corner is part of the model, so a car whose cable turns out to go
      // in at another one is drawn anew.
      _moor3() {
        if (!this._view3 || this._port3 === this._portAt()) return;
        this._closeView();
        this._openView();
      }

      /* Which corner the cable goes in: `charge_port:`, or by the car's name,
       * as the integration knows no model to go by - an EX2 or E2 charges at
       * its rear left, a Starray at its rear right, an EX5 at its front
       * right. */
      _portAt() {
        const set = String(this._config.charge_port || "").toLowerCase();
        if (DOORS.includes(set)) return set;
        const hass = this._hass, st = hass && this._prefix && this._st("sensor.battery");
        const own = st && hass.entities && hass.entities[st.entity_id];
        const dev = (own && hass.devices && hass.devices[own.device_id]) || {};
        const name = [this._prefix, this._config.name, dev.name, dev.name_by_user].join(" ").replace(/_/g, " ");
        return /\bex?2\b/i.test(name) ? "rl" : /starray/i.test(name) ? "rr" : "fr";
      }

      /* ---- what the car reports ---- */

      _on3(id) { const st = this._st(id); return !!st && st.state === "on"; }

      /* What the cabin is doing, for the model: whether the air blows, how
       * hard each front seat heats or cools, the wheel and the windscreen. A
       * rapid preset works the seats and the wheel itself, whatever their own
       * controls say meanwhile. */
      _cabin3(s) {
        const level = (key) => {
          const st = this._st(`select.${key}`), a = st && st.attributes;
          const opts = a && Array.isArray(a.options) ? a.options : [];
          return opts.length > 1 ? Math.max(0, opts.indexOf(st.state)) / (opts.length - 1) : 0;
        };
        const on = this._climateOn(s.climate), preset = on ? this._preset() : "none";
        const warm = preset === "Rapid Warming", cool = preset === "Rapid Cooling";
        const seat = (who) => {
          const heat = Math.max(level(`seat_heat_${who}`), warm ? .9 : 0);
          const vent = Math.max(level(`seat_vent_${who}`), cool ? .9 : 0);
          return heat >= vent ? { by: heat, cold: false } : { by: vent, cold: true };
        };
        return { on, warm, cool, driver: seat("driver"), passenger: seat("passenger"),
          fresh: this._on3("switch.g_clean"), wheel: this._on3("switch.steering_wheel_heat") || warm,
          melt: this._on3("switch.defrost"), comfort: this._on3("switch.parking_comfort"),
          target: on ? Number((s.climate.attributes || {}).temperature) : NaN };
      }

      _read3() {
        const s = this._carState(), rhd = this._isRHD();
        // Open, shut, not known now (null), or nothing there to say it
        // (undefined), which the card then says nothing about either.
        const opening = (suffix) => {
          const st = this._st(`binary_sensor.${suffix}`);
          return OK(st) ? st.state === "on" : st ? null : undefined;
        };
        // A car that is not known to have no sunroof is given one, and where
        // there is none it reads unknown for good: that is not known only once
        // it has been, or when the reading is cut off.
        const roof = this._st("cover.sunroof");
        if (OK(roof)) this._told3[roof.entity_id] = true;
        const lost = roof && (this._told3[roof.entity_id] || roof.state === "unavailable");
        // The driver sits left in left-hand-drive markets, as in the top
        // view; the rear doors and the tires are named by side.
        const wins = this._st("cover.all_windows"), lock = this._st("lock.doors");
        const known = wins && OK(wins), a = (wins && wins.attributes) || {};
        const down = known && Array.isArray(a.open_windows) ? a.open_windows : [];
        const win = (role) => (known ? down.indexOf(role) >= 0 : wins ? null : undefined);
        const driver = opening("door_driver"), passenger = opening("door_passenger");
        const tires = { fl: "front_left", fr: "front_right", rl: "rear_left", rr: "rear_right" };
        const each = (fn) => DOORS.reduce((o, k) => { o[k] = fn(tires[k]); return o; }, {});
        const raw = {};
        DOORS.forEach((k) => { raw[tires[k]] = this._st(`sensor.tire_${tires[k]}`); });
        const some = Object.values(raw).some((st) => NUM(st) > 0);
        return {
          s, rhd, driving: this._isDriving(), plugged: this._plugged(s), tint: this._cabinTint(s),
          cabin: this._cabin3(s), shade: this._st("cover.sunshade"),
          doors: { fl: rhd ? passenger : driver, fr: rhd ? driver : passenger,
            rl: opening("door_rear_left"), rr: opening("door_rear_right") },
          windows: { fl: win(rhd ? "passenger" : "driver"), fr: win(rhd ? "driver" : "passenger"),
            rl: win("rear_left"), rr: win("rear_right") },
          // How far down the one furthest down is: all the car tells of them.
          down: a.current_position > 0 && a.current_position < 100 ? a.current_position / 100 : 1,
          hood: opening("hood"), trunk: opening("trunk"),
          roof: OK(roof) ? ["open", "opening"].includes(roof.state) : lost ? null : undefined,
          lock: lock && (lock.state === "locked" || lock.state === "unlocked") ? lock.state === "locked" : null,
          tires: each((c) => this._tire(c)), tireState: this._tireStates(),
          // A car that reports no tire at all, such as an E2, says nothing
          // about them; one whose readings are cut off says so.
          tireOf: each((c) => { const st = raw[c]; return !!st && (some || st.state === "unavailable"); }),
        };
      }

      /* Each part's name, its words and their tone: warn and bad ask for a
       * look, good is something running, none is a part that says nothing. A
       * part this car has not is left out. */
      _words3(d) {
        const open = this._t("topview.open", "Open"), closed = this._t("topview.closed", "Closed");
        const dash = this._t("topview.unknown", "—"), W = {};
        const lid = (v) => (v == null ? [dash, "none"] : v ? [open, "warn"] : [closed, ""]);
        const front = [this._t("card3d.door_driver", "Driver door"), this._t("card3d.door_passenger", "Passenger door")];
        const doors = {
          fl: front[d.rhd ? 1 : 0], fr: front[d.rhd ? 0 : 1],
          rl: this._t("card3d.door_rear_left", "Rear left door"),
          rr: this._t("card3d.door_rear_right", "Rear right door"),
        };
        const wheels = {
          fl: this._t("card3d.tire_fl", "Front left tire"), fr: this._t("card3d.tire_fr", "Front right tire"),
          rl: this._t("card3d.tire_rl", "Rear left tire"), rr: this._t("card3d.tire_rr", "Rear right tire"),
        };
        const low = this._t("topview.tire_low", "LOW"), flat = this._t("topview.tire_flat", "FLAT");
        DOORS.forEach((k) => {
          if (d.doors[k] !== undefined) {
            const [word, tone] = d.doors[k] === false && d.windows[k]
              ? [this._t("card3d.window_open", "Window open"), "warn"] : lid(d.doors[k]);
            const shut = d.doors[k] === false && d.lock != null;
            W[k] = { name: doors[k], word, tone, mark: !shut ? "" : d.lock ? "lock" : "unlock" };
          }
          if (d.tireOf[k]) {
            const t = d.tires[k], st = d.tireState[k], mute = st === "na" || t.value === "—";
            W["t" + k] = { name: wheels[k], tone: st === "flat" ? "bad" : st === "low" ? "warn" : mute ? "none" : "",
              word: mute ? dash : st === "flat" ? `${flat} · ${t.value}` : st === "low" ? `${low} · ${t.value}`
                : t.unit ? `${t.value} ${t.unit}` : t.value };
          }
        });
        const put = (k, name, v) => {
          if (v === undefined) return;
          const [word, tone] = lid(v);
          W[k] = { name, word, tone };
        };
        put("hood", this._t("label.hood", "Hood"), d.hood);
        put("trunk", this._bootWord(), d.trunk);
        put("roof", this._t("label.sunroof", "Sunroof"), d.roof);
        const conn = d.s.conn, power = this._st("sensor.charging_power");
        const charging = this._t("section.charging", "Charging");
        if (conn || d.plugged || d.s.charging) {
          W.port = { name: this._t("card3d.charge_port", "Charge port"), short: charging };
          Object.assign(W.port, d.s.charging
            ? { word: this._powerShort(OK(power) ? power : null) || charging, tone: "good" }
            : d.plugged ? { word: this._t("chip.plugged_in", "Plugged in"), tone: "good" }
            : !OK(conn) ? { word: dash, tone: "none" } : { word: this._t("card3d.unplugged", "Unplugged"), tone: "" });
        }
        const inside = this._st("sensor.interior_temperature"), on = d.cabin.on;
        if (inside || d.s.climate) {
          const temp = OK(inside) && NUM(inside) != null ? `${Math.round(NUM(inside))}°` : dash, goal = d.cabin.target;
          W.cabin = { name: this._t("card3d.cabin", "Cabin"), tone: on ? "good" : temp === dash ? "none" : "",
            word: !on ? temp : isFinite(goal) ? `${temp} → ${String(goal).replace(/\.0$/, "")}°`
              : `${iso(this, temp)} · ${this._t("card3d.on", "on")}`,
            mark: d.tint || (on ? "climate" : d.cabin.melt ? "defrost" : "") };
        }
        if (this._st("button.find_car")) {
          W.lights = { name: this._t("card3d.lights", "Lights"), word: this._t("action.find", "Find"), tone: "" };
        }
        // The two groups the tiles show as one.
        const has = DOORS.filter((k) => W[k]), rims = DOORS.filter((k) => W["t" + k]);
        const ajar = has.filter((k) => d.doors[k] === true).length;
        if (has.length || d.lock != null) {
          W.doors = { name: this._t("card3d.doors", "Doors") };
          Object.assign(W.doors, ajar ? { word: this._t("chip.n_open", "{count} open", { count: ajar }), tone: "warn" }
            : d.lock == null && has.some((k) => d.doors[k] == null) ? { word: dash, tone: "none" }
            : d.lock == null ? { word: closed, tone: "" }
            : d.lock ? { word: this._t("chip.locked", "Locked"), tone: "" }
            : { word: this._t("chip.unlocked", "Unlocked"), tone: "warn" });
        }
        if (rims.length) {
          const count = (st) => rims.filter((k) => d.tireState[k] === st).length;
          W.tires = { name: this._t("section.tires", "Tires") };
          Object.assign(W.tires, count("flat")
            ? { word: this._t("card3d.n_flat", "{count} flat", { count: count("flat") }), tone: "bad" }
            : count("low") ? { word: this._t("card3d.n_low", "{count} low", { count: count("low") }), tone: "warn" }
            : rims.some((k) => W["t" + k].tone === "none") ? { word: dash, tone: "none" }
            : { word: this._t("card3d.tires_ok", "OK"), tone: "" });
        }
        return W;
      }

      /* ---- drawing ---- */

      /* The frame is built once and stays, with the canvas in it: an update
       * from Home Assistant changes the words, the panel and the parts of
       * the model, never the view, so the car does not jump under a finger. */
      _render() {
        if (!this._prefix || this._lostCar()) {
          this._shut3();
          this._blind3();
          this._closeView();
          this._shell3 = null;
          this._missing();
          return;
        }
        const d = this._car3 = this._read3(), W = this._words3(d), lang = this._lang(this._hass);
        // Another car than the last drawing's: no move from the one to the
        // other, and no question asked of the one answered for the other.
        const jump = this._whose3 !== this._prefix;
        if (jump) { this._shut3(); this._lock3 = null; }
        this._whose3 = this._prefix;
        const look = [lang, !!STR[lang], this._hidden("header"), this._hidden("details"),
          !!this._config.transparent].join();
        if (!this._shell3 || this._shell3.parentNode !== this.shadowRoot || look !== this._look3) {
          this._look3 = look;
          this._frame3();
        }
        if (this._sel && !W[this._sel]) this._sel = null;
        this._head3(d);
        this._tiles3(W);
        this._tags3(W);
        this._panel3(d, W);
        const charger = this._r("charger");
        if (charger) charger.innerHTML = this._chargerPanel();
        this._ask3(d, W);
        this._pose3(jump);
        this._wire();
      }

      _r(name) { return this._shell3.querySelector(`[data-r="${name}"]`); }

      _fitActions() {
        super._fitActions();
        // Once two to a row they stay so at that width: a shorter word in one
        // of them would move all that is under them up again.
        const box = this._shell3 && this._r("tiles"), at = box && `${this._lang(this._hass)} ${box.clientWidth}`;
        if (!box || !box.clientWidth || (at === this._pairs3 && box.classList.contains("pairs"))) return;
        this._pairs3 = at;
        this._fitRow(box, () => [...box.querySelectorAll("bdi")].some((word) =>
          word.scrollWidth > word.clientWidth + 1 || word.scrollHeight > word.clientHeight + 1), ["pairs"]);
      }

      /* With `details` in `hide:` nothing is drawn under the car - the part
       * buttons, the panel and the foot - and with `header` nothing above it,
       * the driving notice included: a part's marker still says its state,
       * and the actions a long press offers, or why there are none while
       * driving, are where they were. `transparent: true` leaves out the
       * card's background and its border. */
      _frame3() {
        this._shut3();               // what is asked in the old one, with the camera back from it
        const above = !this._hidden("header"), under = !this._hidden("details");
        const zoom = (key, ic, word) =>
          `<button data-zoom="${key}" title="${esc(word)}" aria-label="${esc(word)}">${icon(ic)}</button>`;
        this.shadowRoot.innerHTML = `<style>${BASE_CSS}${CSS}</style>
          <div class="shell c3${above ? "" : " topless"}${under ? "" : " bottomless"}${
            this._config.transparent ? " clear" : ""}">${!above ? "" : `
            <div data-r="notice"></div>
            <div class="head">
              <div class="who"><div class="title" data-r="title"></div><div class="status" data-r="status"></div></div>
              <div class="lv"><div class="num" data-r="range"></div><div class="micro" data-r="kind"></div>
                <div class="micro" data-r="level"></div><div class="micro" data-r="split"></div></div>
            </div>`}
            <div class="view" data-r="view" tabindex="0" role="group" aria-label="${esc(this._t("card3d.view",
              "The car in 3D. Drag or use the arrow keys to turn it, plus and minus to zoom"))}">
              <div class="spots" data-r="spots"></div>
              <div class="zoom">
                ${zoom("in", "plus", this._t("card3d.closer", "Closer"))}
                ${zoom("out", "minus", this._t("card3d.further", "Further"))}
                ${zoom("home", "whole", this._t("card3d.whole", "Whole car"))}
              </div>
              <svg class="press" data-r="press" viewBox="0 0 64 64" aria-hidden="true">
                <circle cx="32" cy="32" r="27"/></svg>
              <div class="hint" dir="auto" data-r="hint" role="status"></div>
              <div class="veil" data-r="veil" hidden>
                <div class="sheet" dir="auto" data-r="sheet" role="dialog" tabindex="-1"></div></div>
            </div>${!under ? "" : `
            <div class="tiles" data-r="tiles"></div>
            <div data-r="charger"></div>
            <div class="panel" data-r="panel"></div>
            <div class="footer"><span class="micro">Geely Connect</span>
              <span class="micro" dir="auto" data-r="sync"></span></div>`}
          </div>`;
        this._shell3 = this.shadowRoot.querySelector(".shell");
        this._tags = {}; this._tileKey = "";
        if (this._view3) this._hang3();
        if (this.isConnected) this._sight3();
        this._hands3(this._r("view"));
        this._shell3.addEventListener("click", (ev) => {
          if (this._moved3) return;
          if (this._sheet && ev.target.closest(".veil")) { this._answer3(ev); return; }
          const hit = ev.target.closest("[data-part],[data-zoom],[data-whole],[data-more]");
          if (!hit) return;
          if (hit.closest(".panel")) {
            // By this tap's own frame: one that an earlier tap had waited for
            // may come late, on a page this slow, and shows nothing of this.
            const tap = this._tap3 = {};
            this._swapped3 = Infinity;
            onceSeen(() => { if (this._tap3 === tap) this._swapped3 = performance.now(); });
          }
          if (hit.dataset.part) this._select3(hit.dataset.part);
          else if (hit.dataset.more) { this._more3 = !this._more3; this._sig = ""; this._safeRender(); }
          else if (hit.dataset.zoom === "in" || hit.dataset.zoom === "out") {
            if (this._view3) this._view3.zoom(hit.dataset.zoom === "in" ? 1.35 : 1 / 1.35, 0, 0, true);
          } else this._select3(null);
        });
      }

      // The header: the same words in the same order of weight as the top view's.
      _head3(d) {
        const { s } = d, put = (name, text, raw) => {
          const el = this._r(name);
          if (!el || el.was === text) return;        // none where `hide:` leaves it off
          el.was = text;
          el.innerHTML = raw || !text ? text : bdi(text);
        };
        const power = this._st("sensor.charging_power"), online = this._st("binary_sensor.connected");
        const flats = DOORS.some((k) => d.tireState[k] === "flat"), lows = DOORS.some((k) => d.tireState[k] === "low");
        const pace = this._st("sensor.speed"), speed = NUM(pace), n = s.doorsOpen.length;
        put("status", flats ? this._t("status.tire_flat", "Puncture · check tire")
          : s.charging ? this._t("status.charging_line", "Charging{power}",
            { power: OK(power) ? ` · ${iso(this, this._fmt(power))}` : "" })
          : d.driving ? this._t("status.driving_line", "Driving{speed}",
            { speed: speed != null && speed > 0 ? ` · ${iso(this, `${Math.round(speed)} ${UNIT(pace) || "km/h"}`)}` : "" })
          : n ? this._t("status.n_openings_open", "{count} opening{plural} open",
            { count: n, plural: n > 1 ? "s" : "" })
          : lows ? this._t("status.tire_low", "Tire pressure low")
          : this._t("chip.parked", "Parked") + (s.locked ? ` · ${this._lockLine(s)}` : ""));
        const tone = flats ? "danger" : s.charging ? "charging" : !d.driving && (n || lows) ? "warn" : "";
        if (this._r("status")) this._r("status").className = `status ${tone}`;
        put("notice", this._drivingNotice(), true);
        const off = online && (online.state === "off" || !OK(online));
        put("title", this._config.hide_name ? "" : `<i class="dot${off ? " off" : ""}"></i>${bdi(this._title())}`, true);
        const range = OK(s.range) ? Math.round(NUM(s.range)) : "—";
        put("range", `<bdi>${range}<span class="u">${esc(UNIT(s.range) || "km")}</span></bdi>`, true);
        put("level", this._levels(s, s.battery == null ? "—" : Math.round(s.battery)));
        // With a tank, a number alone does not say which range it is.
        put("kind", s.hybrid ? this._rangeLabel(s) : "");
        put("split", this._rangeSplit(s));
        const sync = this._st("sensor.last_updated"), at = OK(sync) ? new Date(sync.state) : null;
        put("sync", !at || isNaN(at) ? "" : this._t("label.synced", "Synced {time}",
          { time: "\u2068" + this._clock(at) + "\u2069" }));
      }

      // The part buttons under the car. They stay the same elements, so the
      // focus on one survives an update.
      _tiles3(W) {
        const list = [["doors", "door"], ["hood", "frunk"], ["trunk", "trunk"], ["roof", "roof"], ["port", "charge"],
          ["tires", "tire"], ["cabin", "climate"], ["lights", "lamp"]].filter(([k]) => W[k]);
        const box = this._r("tiles"), key = list.map(([k]) => k).join();
        if (!box) return;
        if (key !== this._tileKey) {
          this._tileKey = key;
          box.innerHTML = list.map(([k, ic]) =>
            `<button class="tile" data-part="${k}">${icon(ic)}<span><bdi></bdi></span><b><bdi></bdi></b></button>`).join("");
          box.dataset.n = list.length;
        }
        const group = DOORS.includes(this._sel) ? "doors" : TIRES.includes(this._sel) ? "tires" : this._sel;
        list.forEach(([k], i) => {
          const el = box.children[i], w = W[k];
          el.className = `tile ${w.tone}${group === k ? " sel" : ""}`;
          el.setAttribute("aria-pressed", group === k ? "true" : "false");
          el.children[1].firstChild.textContent = w.short || w.name;
          el.children[2].firstChild.textContent = w.word;
        });
      }

      // The markers on the car itself.
      _tags3(W) {
        const box = this._r("spots"), v = this._view3;
        let moved = false;
        for (const k of PARTS) {
          let t = this._tags[k];
          if (!W[k]) { if (t) { t.el.remove(); delete this._tags[k]; } continue; }
          if (!t) {
            const el = document.createElement("button");
            el.className = "spot"; el.dataset.part = k;
            el.innerHTML = "<i></i><span dir=\"auto\"></span>";
            box.append(el);
            t = this._tags[k] = { el, html: null, w: 0, tone: "" };
          }
          const w = W[k], html = `${w.mark ? icon(w.mark) : ""}${esc(w.word)}`;
          if (t.html !== html) { t.html = html; t.el.lastChild.innerHTML = html; t.w = 0; moved = true; }
          t.tone = w.tone;
          t.el.className = `spot ${w.tone}${this._sel === k ? " sel" : ""}${t.bare ? " bare" : ""}`;
          t.el.setAttribute("aria-label", `${w.name}: ${w.word}`);
        }
        // Written anew they may cover one another, and a new one has no
        // place yet: the next frame of the view may be a long time away.
        if (moved && v && v.vp) this._place3(v);
      }

      /* Moves each marker to its part, after every frame the view draws. One
       * whose side faces away is hidden; one whose words would cover a more
       * urgent one's, or the zoom buttons, shows its dot alone. */
      _place3(view) {
        const S = [], port = view.model.port, left = Math.sin(view.cam.yaw) < 0;
        for (const k in this._tags) {
          const t = this._tags[k], sp = k === "port" ? { at: port.dot[0], n: port.dot[1], on: "body" } : SPOTS[k];
          const flip = (v) => (sp.both && left ? [v[0], v[1], -v[2]] : v);
          const q = view.project(sp.on, flip(sp.at), flip(sp.n));
          const inside = q.x > 6 && q.x < view.w - 6 && q.y > 8 && q.y < view.h - 4;
          const seen = inside && q.face > (k === "roof" ? .06 : .12);
          if (seen !== t.seen) { t.seen = seen; t.el.style.visibility = seen ? "visible" : "hidden"; }
          if (!seen) continue;
          if (!t.w) t.w = t.el.lastChild.offsetWidth || 40;
          const x = Math.round(q.x * 2) / 2, y = Math.round(q.y * 2) / 2;
          if (x !== t.x || y !== t.y) { t.x = x; t.y = y; t.el.style.transform = `translate(${x}px,${y}px)`; }
          const urgent = { bad: 4, warn: 3, good: 2, none: 1 }[t.tone] || 0;
          S.push({ t, rank: (this._sel === k ? 8 : 0) + urgent + q.face * .5 + (t.bare ? 0 : .35),
            l: x - t.w / 2 - 3, r: x + t.w / 2 + 3, u: y - 36, b: y - 8 });
        }
        const buttons = { l: view.w - 56, r: view.w, u: view.h - 148, b: view.h };
        S.sort((a, b) => b.rank - a.rank).forEach((a, i) => {
          a.bare = a.l < 0 || a.r > view.w || a.u < 0 || [buttons, ...S.slice(0, i)]
            .some((b) => !b.bare && a.l < b.r && b.l < a.r && a.u < b.b && b.u < a.b);
          if (a.bare !== !!a.t.bare) { a.t.bare = a.bare; a.t.el.classList.toggle("bare", a.bare); }
        });
      }

      /* ---- the panel ---- */

      _panel3(d, W) {
        const sel = this._sel, box = this._r("panel"), at = this.shadowRoot.activeElement;
        if (!box) return;
        const had = at && box.contains(at) ? ["part", "act", "whole", "more"].find((k) => at.dataset[k]) : null;
        box.innerHTML = sel ? this._part3(sel, d, W) : this._whole3(d.s, d.cabin.on);
        // An action a pointer pressed is not one the keyboard is on (_safeRender).
        if (!had || (had === "act" && this._pointed)) return;
        const now = box.querySelector(`[data-${had}="${at.dataset[had]}"]`) || this._r("view");
        now.focus({ preventScroll: true });
      }

      /* The whole car's: its actions and, behind one button, the readings
       * that are of no part of it - the trip, the service and, with a tank,
       * the fuel. A service that is due says so on the button. */
      _whole3(s, on) {
        const name = this._t("section.trip_health", "Trip & health"), fuel = this._t("section.fuel", "Fuel");
        const days = this._st("sensor.days_to_service"), due = OK(days) && NUM(days) != null && NUM(days) <= 30;
        const words = [...(s.hybrid ? [fuel] : []), name,
          ...(due ? [`${this._t("row.service_in", "Service in")} ${iso(this, this._serviceIn(days))}`] : [])];
        return `<div class="actions">${this._actionRow(s, on, this._st("switch.defrost"),
          this._st("switch.window_ventilation"))}</div>${this._navRow()}
          <button class="more${due ? " warn" : ""}" data-more="1" aria-expanded="${this._more3}">${icon("trip")}
            <span>${bdi(words.join(" · "))}</span>${icon("more")}</button>
          ${!this._more3 ? "" : this._tripRows() + (s.hybrid ? `<hr class="hairline">${this._fuelSection(s)}` : "")}`;
      }

      _part3(sel, d, W) {
        const w = W[sel], whole = esc(this._t("card3d.whole", "Whole car"));
        const head = `<div class="ph"><div><h3>${esc(w.name)}</h3><p class="${w.tone}">${bdi(w.word)}</p></div>
          <button class="back" data-whole="1">${icon("whole")}<span>${whole}</span></button></div>`;
        const note = (text) => `<p class="note">${bdi(text)}</p>`;
        const row = (html) => (html ? `<div class="actions">${html}</div>` : "");
        const btn = (key, label, ic, opts) => (this._hidden(key) ? "" : this._actBtn(key, label, ic, opts));
        const mates = (keys) => `<div class="mates">${keys.filter((k) => W[k]).map((k) => `<button data-part="${k}"
          class="mate ${W[k].tone}${sel === k ? " sel" : ""}" aria-pressed="${sel === k}"><span>${bdi(W[k].name)}</span>
          <b>${bdi(W[k].word)}</b></button>`).join("")}</div>`;
        // A cover's Open and Close, as in the climate panel: Open asks twice.
        const pair = (suffix, openKey, closeKey, label, ic) => {
          const st = this._st(`cover.${suffix}`);
          if (!st) return "";
          const up = st.state === "open" || st.state === "opening", armed = this._armed === openKey;
          const open = this._t("action.open", "Open"), sure = this._t("action.confirm_tap", "sure?");
          const room = openKey === "shade_open" ? "" : ` data-room="${esc(armed ? open : sure)}"`;
          const pos = st.attributes && st.attributes.current_position;
          const pct = up && typeof pos === "number" && pos > 0 && pos < 100 ? ` ${pos}%` : "";
          return `<div class="cpair ${up ? "on" : ""}">${icon(ic)}<span>${esc(label)}${pct}</span>
            <button class="cmini${armed ? " armed" : ""}" data-act="${openKey}"${room}>${bdi(armed ? sure : open)}</button>
            <button class="cmini" data-act="${closeKey}">${esc(this._t("action.close", "Close"))}</button></div>`;
        };
        const wrap = (html) => (html ? `<div class="crow wrap">${html}</div>` : "");
        const state = (id) => (this._st(id) || {}).state;
        if (DOORS.includes(sel) || sel === "doors") {
          const lock = btn("lock", this._t("action.lock", "Lock"), "lock", { on: d.lock === true })
            + btn("unlock", this._t("action.unlock", "Unlock"), "unlock");
          return head + (state("lock.doors") ? row(lock) : "")
            + wrap(pair("all_windows", "windows_open", "windows_close", this._t("label.windows", "Windows"), "window"))
            + note(this._t("card3d.car_wide", "Lock, Unlock and the windows act on the whole car.")) + mates(DOORS);
        }
        if (TIRES.includes(sel) || sel === "tires") {
          return head + mates(TIRES) + note(this._t("card3d.tires_note", "Pressures as the car last reported them."));
        }
        if (sel === "hood") {
          return head + (this._hasFrunk() ? row(btn("frunk", this._t("action.frunk", "Frunk"), "frunk"))
            : note(this._t("card3d.no_frunk", "This car has no remote release for the hood.")));
        }
        if (sel === "trunk") {
          const what = this._bootTitle();
          return head + row(btn("trunk", this._bootWord(), "trunk", { title: what })) + note(what);
        }
        if (sel === "roof") {
          return head + wrap(pair("sunroof", "sunroof_open", "sunroof_close", this._t("label.sunroof", "Sunroof"), "roof")
            + pair("sunshade", "shade_open", "shade_close", this._t("label.shade", "Shade"), "shade"));
        }
        if (sel === "port") return head + this._chargingControls() + this._chargingRows(d.s);
        if (sel === "cabin") {
          const melt = state("switch.defrost"), vent = state("switch.window_ventilation");
          const out = NUM(this._st("sensor.exterior_temperature"));
          return head
            + row((d.s.climate ? btn("climate", this._t("action.climate", "Climate"), "climate", { on: d.cabin.on }) : "")
              + (melt ? btn("defrost", this._t("action.defrost", "Defrost"), "defrost", { on: melt === "on" }) : "")
              + (vent ? btn("vent", this._t("action.vent", "Vent"), "vent", { on: vent === "on" }) : ""))
            + (out == null ? "" : note(this._t("label.temp_out", "{temp}° out", { temp: Math.round(out) })))
            + this._climatePanel();
        }
        return head + row(btn("find", this._t("action.find", "Find"), "find"))
          + note(this._t("card3d.find_note", "Find makes the car flash and sound, so it can be spotted."));
      }

      /* ---- actions on the model itself ---- */

      /* What a part can be told, by what the car says now: the button's
       * words, the question that confirms it, and whether it opens
       * something. A switch whose state is not known is left out: a toggle
       * sent then could go either way. */
      _acts3(part, d) {
        const out = [], t = (key, text, subs) => this._t(key, text, subs);
        const add = (key, ic, label, ask, opens = false) => {
          if (!this._hidden(key)) out.push({ key, ic, label, ask, opens });
        };
        const flip = (key, suffix, ic, on, off) => {
          const st = this._st(`switch.${suffix}`);
          if (st && st.state === "on") add(key, ic, off[0], off[1]);
          else if (st && st.state === "off") add(key, ic, on[0], on[1]);
        };
        const cover = (suffix, ic, open, close) => {
          const st = this._st(`cover.${suffix}`);
          if (!st) return;
          const up = st.state === "open" || st.state === "opening", unsure = !OK(st);
          const partly = up && Number((st.attributes || {}).current_position) < 100;
          if (up || unsure) add(close[0], ic, close[1], close[2]);
          if (!up || partly || unsure) add(open[0], ic, open[1], open[2], true);
        };
        if (DOORS.includes(part) || part === "doors") {
          if (this._st("lock.doors")) {
            if (d.lock !== true) {
              add("lock", "lock", t("action.lock", "Lock"), t("card3d.ask_lock", "Lock all the doors?"));
            }
            if (d.lock !== false) {
              add("unlock", "unlock", t("action.unlock", "Unlock"),
                t("card3d.ask_unlock", "Unlock all the doors?"), true);
            }
          }
          cover("all_windows", "window",
            ["windows_open", t("card3d.open_windows", "Open windows"),
              t("card3d.ask_open_windows", "Open all the windows?")],
            ["windows_close", t("card3d.close_windows", "Close windows"),
              t("card3d.ask_close_windows", "Close all the windows?")]);
        } else if (part === "hood") {
          if (this._hasFrunk()) {
            add("frunk", "frunk", t("card3d.release", "Release"), t("card3d.ask_frunk", "Release the hood?"), true);
          }
        } else if (part === "trunk") {
          add("trunk", "trunk", t("card3d.release", "Release"),
            t("card3d.ask_trunk", "Release the {word} latch?", { word: this._bootWord().toLowerCase() }), true);
        } else if (part === "roof") {
          cover("sunroof", "roof",
            ["sunroof_open", t("card3d.open_sunroof", "Open sunroof"),
              t("card3d.ask_open_sunroof", "Open the sunroof?")],
            ["sunroof_close", t("card3d.close_sunroof", "Close sunroof"),
              t("card3d.ask_close_sunroof", "Close the sunroof?")]);
          cover("sunshade", "shade",
            ["shade_open", t("card3d.open_shade", "Open shade"), t("card3d.ask_open_shade", "Open the shade?")],
            ["shade_close", t("card3d.close_shade", "Close shade"), t("card3d.ask_close_shade", "Close the shade?")]);
        } else if (part === "port") {
          flip("charging_sw", "charging", "bolt",
            [t("action.start_charging", "Start charging"), t("card3d.ask_start", "Start charging?")],
            [t("action.stop_charging", "Stop charging"), t("card3d.ask_stop", "Stop charging?")]);
          flip("sched_sw", "scheduled_charging", "charge",
            [t("card3d.schedule_on", "Schedule on"), t("card3d.ask_schedule_on", "Turn the charging schedule on?")],
            [t("card3d.schedule_off", "Schedule off"), t("card3d.ask_schedule_off", "Turn the charging schedule off?")]);
        } else if (part === "cabin") {
          if (OK(d.s.climate)) {
            const { on, warm, cool } = d.cabin;
            add("climate", "climate", ...(on
              ? [t("card3d.climate_off", "Stop climate"), t("card3d.ask_climate_off", "Turn the climate off?")]
              : [t("card3d.climate_on", "Start climate"), t("card3d.ask_climate_on", "Turn the climate on?")]));
            add("rapidheat", "heat", ...(warm
              ? [t("card3d.end_heat", "End rapid heat"), t("card3d.ask_end_heat", "End rapid heating?")]
              : [t("action.rapid_heat", "Rapid heat"), t("card3d.ask_heat", "Start rapid heating?")]));
            add("rapidcool", "cool", ...(cool
              ? [t("card3d.end_cool", "End rapid cool"), t("card3d.ask_end_cool", "End rapid cooling?")]
              : [t("action.rapid_cool", "Rapid cool"),
                t("card3d.ask_cool", "Start rapid cooling? It opens the windows a crack."), true]));
          }
          flip("defrost", "defrost", "defrost",
            [t("card3d.defrost_on", "Start defrost"), t("card3d.ask_defrost_on", "Turn the defrost on?")],
            [t("card3d.defrost_off", "Stop defrost"), t("card3d.ask_defrost_off", "Turn the defrost off?")]);
        } else if (part === "lights") {
          add("find", "find", t("action.find", "Find"), t("card3d.ask_find", "Flash the lights and sound the horn?"));
        }
        return out;
      }

      /* A long press opens the part's actions over the view, where they stay
       * put while the car behind them does not. Choosing one asks, and the
       * answer sends it: nothing goes from a press alone. A part with one
       * action asks at once. */
      _hold3(part) {
        const d = this._car3, v = this._view3;
        if (!d || !this._shell3) return;
        const acts = d.driving ? [] : this._acts3(part, d);
        this._disarm3();
        this._sel = part;
        if (v) {
          // The car steps back and up, to be seen over the sheet, and
          // returns after.
          v.select(this._lit3(part));
          if (!this._under) this._under = { ...v.to };
          const back = { ...this._under, zoom: this._under.zoom * .8 };
          back.y -= .26 * v._dist(back) * v._tan();
          v.look(back);
        }
        this._sheet = { part, pick: acts.length === 1 ? acts[0] : null };
        this._later3();
        this._buzz3("medium");
        try { localStorage.setItem(HELD_ONCE, "1"); } catch (err) { /* private browsing: the hint comes again */ }
        this._sig = "";
        this._safeRender();
        if (this._sheet) this._r("sheet").focus({ preventScroll: true });
        this._clock3();
      }

      // The half second before a question can be answered (CONFIRM_GAP_MS).
      _clock3() {
        const sh = this._sheet;
        if (!sh) return;
        sh.at = Infinity;
        onceSeen(() => { sh.at = performance.now(); });
      }

      _later3() {
        clearTimeout(this._sheetTimer);
        this._sheetTimer = setTimeout(() => this._shut3(), ASK_MS);
      }

      _shut3() {
        clearTimeout(this._sheetTimer);
        const had = this._sheet, v = this._view3;
        this._sheet = null;
        if (this._under && v) v.look(this._under);
        this._under = null;
        if (!this._shell3) return;
        const veil = this._r("veil"), inside = veil.contains(this.shadowRoot.activeElement);
        veil.hidden = true;
        this._r("view").classList.remove("asks");
        if (had && inside) this._r("view").focus({ preventScroll: true });
      }

      // Drawn again with every update, so that its words are the car's now:
      // a question whose action no longer means what was chosen closes, and
      // one the car drives off from says why it cannot be answered - with
      // `header` in `hide:` nothing else on the card would.
      _ask3(d, W) {
        const sh = this._sheet;
        if (!sh) return;
        if (!W[sh.part]) { this._shut3(); return; }
        if (d.driving) sh.pick = null;
        const acts = d.driving ? [] : this._acts3(sh.part, d), w = W[sh.part], p = sh.pick;
        if (p && !acts.some((a) => a.key === p.key && a.ask === p.ask)) { this._shut3(); return; }
        const box = this._r("sheet"), cancel = esc(this._t("card3d.cancel", "Cancel"));
        const btn = (data, cls, a) => `<button class="${cls}${a.opens ? " opens" : ""}" ${data}>${icon(a.ic)}
          <span>${esc(a.label)}</span></button>`;
        const wide = p && ["lock", "unlock", "windows_open", "windows_close"].includes(p.key);
        const note = wide ? this._t("card3d.whole_car", "This acts on the whole car.")
          : p && p.key === "trunk" ? this._t("card3d.by_hand", "The gate is then lifted by hand.") : "";
        const none = d.driving
          ? this._t("status.driving_body", "Remote actions are unavailable until the car is parked")
          : this._t("card3d.no_action", "Nothing to do here from afar: this part only reports.");
        const at = this.shadowRoot.activeElement, back = at && box.contains(at) && at !== box ? at.dataset : null;
        box.innerHTML = p
          ? `<h4>${esc(p.ask)}</h4>${note ? `<p>${esc(note)}</p>` : ""}
            <div class="yn"><button class="no" data-no="1">${cancel}</button>${btn('data-yes="1"', "yes", p)}</div>`
          : `<div class="top"><h4>${esc(w.name)} <i class="${w.tone}">${bdi(w.word)}</i></h4>
              <button data-no="1" title="${cancel}" aria-label="${cancel}">${icon("plus")}</button></div>
            ${acts.length ? `<div class="do">${acts.map((a) => btn(`data-do="${a.key}"`, "", a)).join("")}</div>`
            : `<p>${esc(none)}</p>`}`;
        box.setAttribute("aria-label", p ? p.ask : w.name);
        this._r("veil").hidden = false;
        this._r("view").classList.add("asks");
        if (back) {
          const el = box.querySelector(back.do ? `[data-do="${back.do}"]` : back.yes ? "[data-yes]" : "[data-no]");
          (el || box).focus({ preventScroll: true });
        }
      }

      _answer3(ev) {
        const sh = this._sheet, at = ev.timeStamp || performance.now();
        const hit = ev.target.closest("[data-do],[data-yes],[data-no]");
        if (!hit) { if (ev.target.classList.contains("veil")) this._shut3(); return; }
        if (hit.dataset.no) { this._shut3(); return; }
        if (hit.disabled) return;
        if (hit.dataset.do) {
          const pick = this._acts3(sh.part, this._car3).find((a) => a.key === hit.dataset.do);
          if (!pick) { this._shut3(); return; }
          this._sheet = { part: sh.part, pick };
          this._later3();
          this._ask3(this._car3, this._words3(this._car3));
          this._applyGate();
          this._r("sheet").focus({ preventScroll: true });
          this._clock3();
          return;
        }
        // The second half of a double tap is not an answer (_guarded).
        if (!sh.pick || at - sh.at < CONFIRM_GAP_MS) return;
        // What the car says may have changed while this press was held, when
        // nothing is drawn (_holdDrawing).
        const still = this._acts3(sh.part, this._read3()).some((a) => a.key === sh.pick.key && a.ask === sh.pick.ask);
        this._shut3();
        if (!still) return;
        this._sent3 = false;
        this._onAction(sh.pick.key, true, at);
        if (!this._sent3) return;
        this._say3(this._t("card3d.sent", "Sent: {name}", { name: sh.pick.label }));
        this._buzz3("success");
      }

      // The sheet's buttons stand down with the rest: a command is under
      // way, or the car is moving.
      _applyGate() {
        super._applyGate();
        if (!this._sheet || !this._shell3) return;
        const off = this._controlsHeld() || this._isDriving();
        this._r("sheet").querySelectorAll("[data-do],[data-yes]").forEach((el) => {
          const key = el.dataset.do || (this._sheet && this._sheet.pick && this._sheet.pick.key) || "";
          el.disabled = String(key).indexOf("charger_") === 0 ? false : off;
        });
      }

      // An opening armed on one part's panel is let go when another is picked.
      _disarm3() {
        if (!this._armed) return;
        clearTimeout(this._armedTimer);
        this._armed = null;
      }

      // The companion apps turn this into a tap of the phone's motor.
      _buzz3(kind) { window.dispatchEvent(new CustomEvent("haptic", { detail: kind })); }

      _say3(text, ms = 1500) {
        if (!this._shell3) return;
        const el = this._r("hint");
        el.textContent = text;
        el.classList.add("on");
        clearTimeout(this._hintTimer);
        this._hintTimer = setTimeout(() => el.classList.remove("on"), ms);
      }

      /* ---- the view ---- */

      /* The view's window, whose size and sight the view follows. The model
       * is asked for the first time the window is in sight, or nearly: a card
       * far down a dashboard, or in the card picker, costs nothing before. */
      _sight3() {
        this._blind3();
        const box = this._r("view");
        this._watch3 = [
          new ResizeObserver(() => { if (this._view3) this._view3.resize(box.clientWidth, box.clientHeight); }),
          new IntersectionObserver((seen) => {
            this._seen3 = seen[seen.length - 1].isIntersecting;
            if (this._view3) this._view3.show(this._seen3); else this._openView();
          }, { rootMargin: "200px" }),
        ];
        this._watch3.forEach((w) => w.observe(box));
      }

      _blind3() {
        if (this._watch3) this._watch3.forEach((w) => w.disconnect());
        this._watch3 = null;
        this._seen3 = false;
      }

      _openView() {
        if (this._view3 || this._asked3 || !this._seen3 || !this._shell3 || document.hidden) return;
        const port = this._portAt(), v = new Car3DView((view) => this._place3(view));
        this._asked3 = v;
        // The first WebGL after a browser starts can hold the page for a
        // quarter of a second, so it waits for a moment the page has to spare.
        modelFor(port).then((model) => idle().then(() => (this._asked3 === v ? v.start(model) : null))).then(() => {
          if (this._asked3 !== v) { v.stop(); return; }
          this._asked3 = null;
          if (port !== this._portAt()) { v.stop(); this._openView(); return; }
          this._startView(port, v);
        }, (err) => {
          const taken = v.context && v.context.isContextLost();
          v.stop();
          if (this._asked3 !== v) return;
          this._asked3 = null;
          // Taken away in the middle, as from a page another app has just
          // covered, it is asked for again.
          if (taken) { setTimeout(() => this._openView(), 4000); return; }
          // Nothing to draw with: geely-card.js puts the card from above here.
          this.dispatchEvent(new CustomEvent("geely-no-3d", { detail: String((err && err.message) || err) }));
        });
      }

      _startView(port, v) {
        this._view3 = v;
        this._port3 = port;
        v.onLost = () => { this._closeView(); this._openView(); };
        v.shown = this._seen3;
        this._tones3();
        this._pose3(true);
        // From the side that has something to say: the cable's, or the driver's.
        const d = this._car3, plug = d.plugged || d.s.charging;
        if (plug ? v.model.port.s > 0 : d.rhd) v.home.yaw = Math.abs(v.home.yaw);
        const from = this._cam3 || { ...v.home, yaw: v.home.yaw * 1.75, pitch: v.home.pitch + .05 };
        v.cam = { ...from }; v.to = { ...from };
        this._hang3();
        if (!this._cam3) v.look(v.home);
        if (this._sel) v.select(this._lit3(this._sel));
        let told = !!this._cam3;
        try { told = told || !!localStorage.getItem(HELD_ONCE); } catch (err) { /* none here */ }
        if (!told) this._say3(this._t("card3d.hold", "Hold a part for its actions"), 4200);
      }

      // The canvas in its window.
      _hang3() {
        const box = this._r("view");
        box.prepend(this._view3.canvas);
        this._view3.resize(box.clientWidth, box.clientHeight);
        this._view3.request();
      }

      _closeView() {
        this._asked3 = null;
        const v = this._view3;
        if (!v) return;
        clearTimeout(this._waitTimer);
        this._cam3 = { ...v.to };
        v.stop();
        v.canvas.remove();
        this._view3 = null;
      }

      /* The colours the view shares with the page: the paint (`color:`), the
       * accent, and whether the card is a dark one. */
      _tones3() {
        const v = this._view3;
        if (!v || !this._shell3) return;
        const probe = document.createElement("i");
        probe.style.display = "none";
        this._shell3.append(probe);
        // Written by the browser as rgb(), 0 to 255, or color(srgb), 0 to 1;
        // anything else is no colour to it, or one the paint cannot take.
        const rgb = (css) => {
          probe.style.color = ""; probe.style.color = css;
          const c = probe.style.color ? getComputedStyle(probe).color : "", most = c.startsWith("rgb") ? 255 : 1;
          const m = /^(rgba?\(|color\(srgb )/.test(c) && c.match(/[\d.]+/g);
          return m && m.length >= 3 ? m.slice(0, 3).map((n) => Math.min(1, Number(n) / most)) : null;
        };
        v.paint = (this._config.color && rgb(String(this._config.color))) || PAINT;
        v.accent = rgb(ACCENT) || v.accent;
        const text = rgb("var(--primary-text-color, #1c1c1e)") || [0, 0, 0];
        v.dark = text[0] + text[1] + text[2] > 1.5;
        v.track = v.dark ? [.62, .66, .70] : [.45, .48, .52];
        probe.remove();
        v.request();
      }

      /* The model takes the car's state, in place: what opened swings open,
       * the glass goes down, the air blows. */
      _pose3(jump) {
        const v = this._view3, d = this._car3;
        if (!v || !d) return;
        // Everything at once and still: `animations: false`, or a system set
        // to reduce motion.
        v.still = this._config.animations === false || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        const on = (x) => (x ? 1 : 0), c = d.cabin, plug = d.plugged || d.s.charging;
        const L = d.rhd ? c.passenger : c.driver, R = d.rhd ? c.driver : c.passenger;
        const fuel = NUM(d.s.fuelPct), level = d.s.battery != null ? d.s.battery : fuel;
        const go = {
          hood: on(d.hood), trunk: on(d.trunk), roof: on(d.roof),
          shade: on(d.shade && ["open", "opening"].includes(d.shade.state)),
          // As last read while the lock says nothing, or "unlocking".
          fold: on((d.lock == null ? this._lock3 : d.lock) && !d.driving), lamp: on(d.driving),
          flap: on(plug), cable: on(plug), charge: on(d.s.charging), batt: Math.max(0, Math.min(1, (level || 0) / 100)),
          cab: !d.tint ? 0 : c.warm || c.cool ? 1.5 : 1, air: on(c.on || c.fresh), melt: on(c.melt),
          steer: on(c.wheel), seatl: L.by, seatr: R.by,
        };
        // A part whose state is not known is drawn shut, and grey.
        const ghost = { hood: d.hood === null, trunk: d.trunk === null, roof: d.roof === null };
        ghost.port = ghost.flap = !plug && !!d.s.conn && !OK(d.s.conn);
        DOORS.forEach((k) => {
          // As the car reports them, and never less than can be seen: vented,
          // they read open by 8 %.
          go["d" + k] = on(d.doors[k]); go["w" + k] = d.windows[k] ? Math.max(.16, d.down) : 0;
          for (const st of ["low", "flat", "na"]) go[st + k] = on(d.tireState[k] === st);
          ghost[k] = d.doors[k] === null; ghost["g" + k] = d.windows[k] === null;
          ghost["w" + k] = d.tireOf[k] && d.tires[k].value === "—" && d.tireState[k] !== "na";
        });
        ghost.ml = ghost.fl; ghost.mr = ghost.fr;
        const redraw = JSON.stringify(v.ghost) !== JSON.stringify(ghost);
        v.ghost = ghost;
        v.ring = d.s.battery == null && fuel != null ? [.55, .58, .63]
          : d.s.battery != null && d.s.battery <= 20 && !d.s.charging ? [.91, .63, .23] : null;
        const HOT = [1, .3, .04], COLD = [.08, .42, 1];
        if (d.tint) v.cabin = d.tint === "cool" ? [.12, .5, 1] : [1, .4, .08];
        v.breeze = d.tint === "heat" ? [1, .45, .12] : d.tint === "cool" ? [.25, .62, 1] : [.45, .9, .75];
        if (L.by) v.glow.l = L.cold ? COLD : HOT;
        if (R.by) v.glow.r = R.cold ? COLD : HOT;
        v.hasShade = !!OK(d.shade); v.right = d.rhd;
        const flow = JSON.stringify([d.s.charging, d.tint, c.on, c.fresh, c.melt, c.warm, c.cool, d.windows, d.down]);
        if (flow !== this._flow3 && (d.s.charging || go.air || go.melt || DOORS.some((k) => go["w" + k]))) {
          v.flowUntil = performance.now() + FLOW_MS;
        }
        this._flow3 = flow;
        // The car's answer to a command: the part it was for stops breathing.
        const says = v.wait && this._sign3(v.wait.what, d);
        if (v.wait && (jump || (says != null && says !== v.wait.was))) { v.wait = null; clearTimeout(this._waitTimer); }
        // The indicators answer a lock or an unlock, between two read states.
        const was = this._lock3;
        const turned = !jump && !v.still && was != null && d.lock != null && was !== d.lock;
        if (turned) v.flashAt = performance.now();
        if (d.lock != null) this._lock3 = d.lock;
        v.set(go, jump);
        if (redraw || turned) v.request();
      }

      /* A double tap on what changes the panel - "Whole car", another door -
       * is not a press on the button that has come under the finger, nor is
       * a second tap on a page that has not drawn the change yet. */
      _onAction(key, confirmed = false, at = performance.now()) {
        if (!confirmed && at - this._swapped3 < CONFIRM_GAP_MS) return;
        super._onAction(key, confirmed, at);
      }

      /* Every command goes through here on its way out: the part it is for
       * breathes from the press until its state changes, so the model shows
       * that something was asked. A door, a lid, the glass and the lock move
       * when the car says so; the climate, the seats and the switches read as
       * asked for up to a minute before that, on every card. */
      _call(domain, service, suffix, ...rest) {
        const held = this._waiting() || this._isDriving(), out = super._call(domain, service, suffix, ...rest);
        const v = this._view3, d = this._car3;
        this._sent3 = !held;
        if (held || !v || !d) return out;
        const now = performance.now();
        if (suffix === "refresh_data" || suffix === "find_car") {
          if (suffix === "refresh_data" && !v.still) { v.rippleAt = now; v.request(); }
          return out;
        }
        const what = FOR[suffix] || "cabin", parts = PIECES[what] || [what];
        const mine = v.wait = { parts, what, was: this._sign3(what, d), from: now, until: now + BREATHE_MS };
        const over = () => { if (v.wait === mine) { v.wait = null; v.request(); } };
        clearTimeout(this._waitTimer);
        this._waitTimer = setTimeout(over, ANSWER_MS);
        if (out && out.then) out.then((r) => { if (r === NOT_SENT) over(); }, over);
        v.request();
        return out;
      }

      // What a command on a part would change, as one string to compare. The
      // lock has none while it says "locking" or "unlocking": that is the
      // command again, not the car's answer to it.
      _sign3(what, d) {
        if (what === "doors" && d.lock == null) return null;
        const state = (id) => (this._st(id) || {}).state;
        return JSON.stringify(what === "doors" ? d.lock : what === "windows" ? [d.windows, d.down]
          : what === "roof" ? [d.roof, state("cover.sunshade")] : what === "trunk" ? d.trunk : what === "hood" ? d.hood
          : what === "port" ? [d.s.charging, d.plugged, state("switch.scheduled_charging"),
            state("time.scheduled_charging_start"), state("time.scheduled_charging_end")]
          : [d.cabin, d.tint, state("climate.climate")]);
      }

      _onFind() {
        const v = this._view3;
        if (!v || v.still) return;
        v.flashAt = v.rippleAt = performance.now();
        v.look({ ...v.home, yaw: v.cam.yaw });
      }

      // The pieces of the model that light up with a part.
      _lit3(part) {
        if (DOORS.includes(part)) return [part, part === "fl" ? "ml" : part === "fr" ? "mr" : part];
        if (TIRES.includes(part)) return ["w" + part.slice(1)];
        return part === "doors" ? DOORS : part === "tires" ? DOORS.map((k) => "w" + k)
          : part === "port" ? ["port", "flap", "cable"] : [part];
      }

      /* Picks a part: its panel, its glow, and the camera round to it from
       * the side the viewer is on. */
      _select3(part) {
        const v = this._view3;
        this._disarm3();
        this._shut3();
        this._sel = part;
        if (v) {
          v.select(part ? this._lit3(part) : []);
          const D = Math.PI / 180, left = Math.sin(v.cam.yaw) < 0 ? -1 : 1;
          let c = null;
          if (part === "doors") c = [68 * left, 13, 1.18, 0, .8, .2 * left];
          else if (part === "tires") c = [70 * left, 7, 1.12, 0, .6, 0];
          else if (part === "port") {
            const [x, y, z] = v.model.port.dot[0];
            c = [(x > 0 ? 62 : 116) * v.model.port.s, 13, 1.9, x * .8, y * .85, z * .6];
          } else if (part) {
            const { cam, m } = SPOTS[part];
            c = [cam[0] * (m ? left : 1), ...cam.slice(1)];
          }
          v.look(c ? { yaw: c[0] * D, pitch: c[1] * D, zoom: c[2], x: c[3], y: c[4], z: c[5] } : v.home);
        }
        this._sig = "";
        this._safeRender();
      }

      // What a tap on the model means, from the piece it landed on and where.
      _under3(hit) {
        const p = hit.part, roof = this._tags.roof ? "roof" : "cabin", [x, y, z] = hit.p;
        const end = x > 0 ? "f" : "r", arch = Math.hypot(x - (x > 0 ? CAR3D.AXF : CAR3D.AXR), y - CAR3D.WY) < .52;
        const part = DOORS.includes(p) || p === "hood" || p === "trunk" ? p : p === "ml" || p === "mr" ? "f" + p[1]
          : /^w[fr][lr]$/.test(p) ? "t" + p.slice(1) : p === "roof" || p === "shade" ? roof : p === "steer" ? "cabin"
          : p !== "body" ? "port" : hit.glass ? (y > 1.57 ? roof : "cabin") : arch ? "t" + end + (z > 0 ? "r" : "l")
          : x > 1.85 ? "lights" : x < -1.85 ? "trunk" : y > 1.45 ? roof : null;
        return part && this._tags[part] ? part : null;
      }

      /* Fingers, mouse and keys on the view. One pointer turns the car, two
       * bring it closer and move it; a swipe up or down scrolls the page as
       * anywhere on it (touch-action), and so does the wheel, unless Ctrl is
       * held. A pointer that moved turns the car and does nothing else, and
       * one held still opens the part's actions (_hold3). */
      _hands3(box) {
        const P = new Map(), ring = this._r("press");
        let from = null, at = 0, trail = [], press = 0, held = false;
        const rest = () => { clearTimeout(press); press = 0; ring.classList.remove("on"); };
        const mid = () => {
          const [a, b] = [...P.values()];
          return b ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, d: Math.hypot(a.x - b.x, a.y - b.y) || 1 } : null;
        };
        const local = (x, y) => {
          const r = box.getBoundingClientRect();
          return [x - r.left, y - r.top, r.width, r.height];
        };
        const partAt = (el, x, y) => {
          const spot = el.closest && el.closest(".spot");
          if (spot) return spot.dataset.part;
          const hit = this._view3 && this._view3.pick(...local(x, y));
          return hit ? this._under3(hit) : null;
        };
        box.addEventListener("pointerdown", (ev) => {
          if (ev.pointerType === "mouse" && ev.button !== 0) return;
          if (ev.target.closest(".zoom,.veil")) { this._moved3 = false; return; }
          // The first of its kind to go down: what is still held here went up
          // where the view could not hear of it.
          if (ev.isPrimary) P.clear();
          P.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
          rest();
          if (P.size > 1) return;
          this._moved3 = held = false;
          from = { x: ev.clientX, y: ev.clientY }; at = performance.now(); trail = [];
          if (!this._view3) return;
          this._view3.spin = [0, 0];
          const [x, y] = local(ev.clientX, ev.clientY), on = ev.target;
          ring.style.transform = `translate(${x - 32}px,${y - 32}px)`;
          ring.classList.add("on");
          press = setTimeout(() => {
            rest();
            const part = partAt(on, from.x, from.y);
            if (!part || !this.isConnected) return;
            held = this._moved3 = true;               // the release is no tap
            this._hold3(part);
          }, HOLD_MS);
        });
        box.addEventListener("pointermove", (ev) => {
          const p = P.get(ev.pointerId), v = this._view3;
          if (!p || !v || held) return;
          const two = mid(), dx = ev.clientX - p.x, dy = ev.clientY - p.y;
          if (!this._moved3 && !two && Math.hypot(ev.clientX - from.x, ev.clientY - from.y) < 6) return;
          if (!this._moved3) { this._moved3 = true; box.classList.add("drag"); rest(); }
          if (!box.hasPointerCapture(ev.pointerId)) {
            try { box.setPointerCapture(ev.pointerId); } catch (err) { /* already up */ }
          }
          p.x = ev.clientX; p.y = ev.clientY;
          if (two) {
            const now = mid(), [mx, my, w, h] = local(now.x, now.y);
            v.zoom(now.d / two.d, mx / w * 2 - 1, my / h * 2 - 1);
            v.pan(now.x - two.x, now.y - two.y);
          } else if (ev.shiftKey) { v.pan(dx, dy); trail = []; } else {
            v.turn(dx, dy);
            const t = performance.now();
            trail.push([t, dx, dy]);
            while (t - trail[0][0] > 90) trail.shift();
          }
        });
        const up = (ev) => {
          rest();
          if (!P.delete(ev.pointerId) || P.size) { trail = []; return; }
          // A click this release brings is no answer to what the press asked,
          // however late the page gets to it.
          if (held && this._sheet) this._sheet.at = performance.now();
          box.classList.remove("drag");
          // Until the click this release may still bring has come and gone.
          if (this._moved3) setTimeout(() => { if (!P.size) this._moved3 = false; }, 80);
          // Let go of in motion, the car turns on a little.
          const v = this._view3, t = performance.now(), run = trail;
          trail = [];
          if (!v || v.still || held || !this._moved3 || ev.type !== "pointerup") return;
          if (run.length < 2 || t - run[run.length - 1][0] > 40) return;
          const span = Math.max(16, t - run[0][0]) / 1000, sum = (i) => run.reduce((a, m) => a + m[i], 0);
          v.spin = [sum(1) / span, sum(2) / span * .4];
          v.request();
        };
        box.addEventListener("pointerup", up);
        box.addEventListener("pointercancel", up);
        // A mouse let go outside is not heard here. One that turns the car is
        // held by the view, and does not leave it.
        box.addEventListener("pointerleave", (ev) => { rest(); P.delete(ev.pointerId); });
        box.addEventListener("click", (ev) => {
          const v = this._view3;
          if (this._moved3 || !v || ev.target.closest("button,.veil") || performance.now() - at > 600) return;
          const hit = v.pick(...local(ev.clientX, ev.clientY)), part = hit && this._under3(hit);
          if (part) this._select3(part);
          else if (!hit && this._sel) this._select3(null);
        });
        // A right-hand click, or the menu key on a marker, opens the same
        // actions at once; a long touch's own menu is not wanted here.
        box.addEventListener("contextmenu", (ev) => {
          const touch = ev.pointerType === "touch" || ev.pointerType === "pen";
          if (touch && ev.target.closest(".veil")) ev.preventDefault();      // at its release, over the question
          if (ev.target.closest(".veil,.zoom") || !this._view3) return;
          ev.preventDefault();
          if (touch || (held && P.size)) return;
          rest();
          const part = partAt(ev.target, ev.clientX, ev.clientY);
          if (part) this._hold3(part);
        });
        box.addEventListener("wheel", (ev) => {
          const v = this._view3;
          if (!v || ev.target.closest(".veil")) return;
          if (!ev.ctrlKey && !ev.metaKey) {
            this._say3(this._t("card3d.wheel", "Ctrl + scroll to zoom"), 1200);
            return;
          }
          ev.preventDefault();
          const [x, y, w, h] = local(ev.clientX, ev.clientY), step = ev.deltaMode ? .05 : ev.deltaY % 1 ? .01 : .0022;
          v.zoom(Math.exp(-ev.deltaY * step), x / w * 2 - 1, y / h * 2 - 1);
        }, { passive: false });
        box.addEventListener("keydown", (ev) => {
          if (ev.key === "Escape" && this._sheet) { this._shut3(); ev.stopPropagation(); return; }
          const v = this._view3, k = ev.key;
          if (!v || ev.target !== box || ev.ctrlKey || ev.metaKey || ev.altKey) return;
          const turn = { ArrowLeft: [-36, 0], ArrowRight: [36, 0], ArrowUp: [0, -24], ArrowDown: [0, 24] }[k];
          if (turn) v.turn(...turn);
          else if (k === "+" || k === "=") v.zoom(1.2, 0, 0, true);
          else if (k === "-") v.zoom(1 / 1.2, 0, 0, true);
          else if (k === "0" || k === "Home" || k === "Escape") this._select3(null);
          else return;
          ev.preventDefault();
        });
      }
    }

    return GeelyCar3D;
  };

  // geely-card.js listens for this while it loads the file.
  window.dispatchEvent(new CustomEvent("geely-car-3d", { detail: install }));
})();
