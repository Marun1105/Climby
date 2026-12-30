// servertext.js — the server's messages in Bulgarian.
//
// The server answers in English (`detail` in an error). The Bulgarian app
// showed those sentences as they came: "That code is incorrect or has expired"
// in the middle of a Bulgarian screen. net.js passes every error's `detail`
// through ServerText.t on its way to the screen. A sentence not listed here is
// shown as it came, so a new server message is never lost, only untranslated.
const ServerText = (() => {
  const BG = {
    // signing in and up
    'Incorrect email or password.': 'Грешен имейл или парола.',
    'Incorrect username or email, or password.': 'Грешно потребителско име, имейл или парола.',
    'Please verify your email address before signing in.': 'Първо потвърди имейла си, после влез.',
    'Please agree to the Terms and the Privacy policy to continue.': 'За да продължиш, приеми Условията и Политиката за поверителност.',
    'Please update Climby to the latest version to finish signing up.': 'Обнови Climby до последната версия, за да завършиш регистрацията.',
    'That username is taken.': 'Това потребителско име е заето.',
    'That username is taken. Please choose another.': 'Това потребителско име е заето. Избери друго.',
    'Use 3–20 letters, numbers, dots or underscores, starting and ending with a letter or number.': 'Използвай 3–20 букви, цифри, точки или долни черти, като започваш и завършваш с буква или цифра.',
    'That password is one of the most commonly used ones and is easy to guess. Please choose another.': 'Тази парола е сред най-използваните и лесно се познава. Избери друга.',
    'You are not signed in. Please sign in to continue.': 'Не си влязъл. Влез, за да продължиш.',
    'Your session has expired. Please sign in again.': 'Сесията ти изтече. Влез отново.',
    'This account already has a password. Use “Forgot password” to change it.': 'Този профил вече има парола. Използвай „Забравена парола“, за да я смениш.',
    'This account has no password yet. Set one with the code we email you.': 'Този профил още няма парола. Задай я с кода, който ти изпращаме по имейл.',
    // codes
    'That code is incorrect or has expired.': 'Кодът е грешен или е изтекъл.',
    'That code is wrong or has expired.': 'Кодът е грешен или е изтекъл.',
    'That code is incorrect or has expired. Request a new SMS code and try again.': 'Кодът е грешен или е изтекъл. Поискай нов код по SMS и опитай пак.',
    'That code is incorrect or has expired. A code stops working after several wrong tries; request a new one and it will work.': 'Кодът е грешен или е изтекъл. След няколко грешни опита кодът спира да работи — поискай нов и той ще сработи.',
    'That code is incorrect or has expired, or the password is not the one you chose when signing up. Check the email address you entered, request a new code, or simply sign in if your account is already verified. A code stops working after several wrong tries; a new one always works.': 'Кодът е грешен или е изтекъл, или паролата не е тази от регистрацията. Провери имейла, поискай нов код или просто влез, ако профилът вече е потвърден. След няколко грешни опита кодът спира да работи; новият винаги работи.',
    'That code has expired. Ask for a new one.': 'Кодът е изтекъл. Поискай нов.',
    'That code has had too many wrong tries and no longer works. Ask for a new one.': 'Кодът беше въведен грешно твърде много пъти и вече не работи. Поискай нов.',
    'That code is invalid or has already been used.': 'Кодът е невалиден или вече е използван.',
    'You have asked for several codes in a row. Please use the last one, or wait an hour for a new one.': 'Поиска няколко кода подред. Използвай последния или изчакай час за нов.',
    'We could not generate a code. Please try again.': 'Не успяхме да създадем код. Опитай пак.',
    // phone
    'That phone number does not look valid.': 'Този телефонен номер не изглежда правилен.',
    'That phone number is already verified on another account.': 'Този номер вече е потвърден в друг профил.',
    'Add a phone number first.': 'Първо добави телефонен номер.',
    'We could not send the SMS right now. Please try again later.': 'В момента не можем да изпратим SMS. Опитай по-късно.',
    // age and parents
    'Tell Climby your month and year of birth first.': 'Първо кажи на Climby месеца и годината си на раждане.',
    'A parent needs to allow Climby first. Ask them to open the email we sent.': 'ClimbAI чака разрешение от родител. Помоли го да отвори писмото, което изпратихме.',
    'Sign in to use ClimbAI.': 'Влез, за да използваш ClimbAI.',
    'Choose your month and year of birth.': 'Избери месец и година на раждане.',
    'Check the year of birth.': 'Провери годината на раждане.',
    'Your date of birth is already set. To correct it, write to us from Settings › Help & contact.': 'Датата ти на раждане вече е въведена. За поправка ни пиши от Настройки › Помощ и връзка.',
    'The date of birth is already set. To correct it, write to us from Settings › Help & contact.': 'Датата на раждане вече е въведена. За поправка ни пиши от Настройки › Помощ и връзка.',
    "Climby does not need a parent's yes at your age.": 'На твоята възраст Climby не иска разрешение от родител.',
    "You do not need a parent's yes for this at your age.": 'На твоята възраст за това не се иска разрешение от родител.',
    "A parent switched this off. Only the same parent can allow it again, so use their email address.":
      'Родител го е изключил. Само същият родител може да го разреши отново, затова въведи неговия имейл.',
    "Use your parent's email address, not your own.": 'Въведи имейла на родителя си, не своя.',
    'That is enough emails for today. Try again tomorrow.': 'За днес изпратихме достатъчно писма. Опитай утре.',
    'Only student accounts are asked for this.': 'Това се пита само ученически профили.',
    'Your account type is already set. If it is wrong, write to us from Settings › Help & contact and we will change it.': 'Видът на профила вече е избран. Ако е грешен, пиши ни от Настройки › Помощ и връзка и ще го сменим.',
    // family and classes
    'You cannot link to your own account.': 'Не можеш да се свържеш със собствения си профил.',
    'You are already linked to this student.': 'Вече си свързан с този ученик.',
    'No linked child with Friends set up.': 'Няма свързано дете с настроени Приятели.',
    'A class needs a name.': 'Класът трябва да има име.',
    'Class not found.': 'Класът не е намерен.',
    'No class matches that code. Please check it with your teacher.': 'Няма клас с този код. Провери го с учителя си.',
    'Only teacher accounts can create classes.': 'Само учителски профили могат да създават класове.',
    'That student is not in this class.': 'Този ученик не е в класа.',
    'You are already in this class.': 'Вече си в този клас.',
    'You are not a member of this class.': 'Не си член на този клас.',
    'You cannot join your own class.': 'Не можеш да влезеш в собствения си клас.',
    'You have reached the maximum number of classes.': 'Стигна максималния брой класове.',
    'We could not generate a class code. Please try again.': 'Не успяхме да създадем код за класа. Опитай пак.',
    // friends
    'Nobody with that username.': 'Няма човек с това потребителско име.',
    'No request from that person.': 'Няма покана от този човек.',
    'That is a lot of friends already.': 'Това вече са много приятели.',
    'You already cheered them today.': 'Днес вече го насърчи.',
    'You can cheer friends only.': 'Можеш да насърчаваш само приятели.',
    // pages, photos, phone pairing
    'That is not a picture, or it is too big.': 'Това не е снимка или е твърде голяма.',
    'That is not a picture.': 'Това не е снимка.',
    'Nothing to read.': 'Няма какво да се прочете.',
    'That request is too large.': 'Заявката е твърде голяма.',
    'That pairing code has expired or was already used. Show a new one on your computer.': 'Кодът за свързване е изтекъл или вече е използван. Покажи нов на компютъра.',
    'This phone is no longer linked. Link it again from your computer.': 'Този телефон вече не е свързан. Свържи го отново от компютъра.',
    'This phone is not linked.': 'Този телефон не е свързан.',
    'That device is not linked.': 'Това устройство не е свързано.',
    'Task not found.': 'Задачата не е намерена.',
    'Record not found.': 'Записът не е намерен.',
    'Link not found.': 'Връзката не е намерена.',
    'No such paper.': 'Няма такъв изпит.',
    "Could not reach the Ministry's site. Please try again.": 'Сайтът на МОН не отговаря. Опитай пак.',
    "The Ministry's site did not return this paper.": 'Сайтът на МОН не върна този изпит.',
    'This paper is larger than expected.': 'Този изпит е по-голям от очакваното.',
    'Online voices are not switched on.': 'Онлайн гласовете не са включени.',
    'The online voice is not answering.': 'Онлайн гласът не отговаря.',
    'The online voices are resting until tomorrow.': 'Онлайн гласовете почиват до утре.',
    'Too much reading aloud for now. Please wait a little.': 'Стига четене на глас засега. Изчакай малко.',
    // messages
    'You can message friends only.': 'Можеш да пишеш само на приятели.',
    "They haven't turned messages on yet.": 'Съобщенията там още не са включени.',
    "That's a lot of messages at once. Please wait a moment.": 'Много съобщения наведнъж. Изчакай малко.',
    'The message could not be checked, so it was not sent. Please try again.': 'Съобщението не можа да се провери и затова не е изпратено. Опитай пак.',
    'The message was not sent. Please try again.': 'Съобщението не е изпратено. Опитай пак.',
    // reports
    'Thanks, we already have several reports from you. Please try again later.': 'Благодарим, вече имаме няколко сигнала от теб. Опитай по-късно.',
    'Thanks, we already have your reports. Please wait a moment.': 'Благодарим, сигналите ти са при нас. Изчакай малко.',
    'That report is closed. Please send a new one.': 'Този сигнал е затворен. Изпрати нов.',
    'That report was not found.': 'Сигналът не е намерен.',
  };

  // Every "Too many … Please wait a moment" is the same thing to a student.
  const WAIT = /^Too many [^.]*\.( Please wait (a moment|a little)( and try again)?\.)?$|^That's a lot of changes at once\. Please wait a moment\.$/;
  const PATTERNS = [
    [/^Too many wrong passwords\. Try again in (\d+) s\.$/, m => `Твърде много грешни пароли. Опитай пак след ${m[1]} с.`],
    [/^Your username is @(\S+) — Friends uses that one\.$/, m => `Потребителското ти име е @${m[1]} — Приятели използва него.`],
    [WAIT, () => 'Твърде много опити за кратко време. Изчакай малко и опитай пак.'],
  ];

  function t(message) {
    if (typeof message !== 'string' || !message) return message;
    if (!(window.I18n && I18n.get() === 'bg')) return message;
    const text = message.trim();
    if (BG[text]) return BG[text];
    for (const [re, make] of PATTERNS) { const m = text.match(re); if (m) return make(m); }
    return message;
  }

  return { t };
})();

window.ServerText = ServerText;
