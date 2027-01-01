/* Plain-language help. Add a row and it appears in the guide and in Ctrl+K search.
   [id, question, module, command to type, steps, extra search words] */
window.NEXUS_GUIDE = [
  ["reactionroles","How do I set up reaction roles?","Server Management","/reaction-roles",["Pick the roles members can choose.","Pick the channel.","Change the text, names or emojis if you like, then press Post menu."],"self role buttons menu"],
  ["logs","How do I see what NEXUS has been doing?","Server Management","",["Open Server Management on this site and pick a log channel under Logging.","Give NEXUS View Audit Log so server changes show up too."],"log audit history actions"],
  ["builders","How do I let someone build raid content?","Games","/builder invite",["Pick the member, the builder and how long.","They redeem the token with /builder redeem.","Advanced Coding stays off unless you set allow_code."],"invite moveset crate boss access"],
  ["start","How do I set up NEXUS?","Start here","/nexus",["Open the dashboard and pick your server.","Switch on only the modules you want.","In Discord, type /nexus. Everything else starts there."],"begin new install help"],
  ["party","How do I find people for a boss?","Games","/raid-finder post",["Pick a boss, date, time and your time zone.","Others press Join on the post.","The party is reminded 15 minutes before."],"lfg group team schedule"],
  ["pings","How do I get told about raids?","Games","/raid-finder alerts",["Staff pick a ping role once with /raid-finder pingrole.","Run alerts to add or remove that role."],"notification role ping"],
  ["fight","How do I fight a boss?","Games","/raid",["Join the lobby and wait for it to start.","Press the moves on the battle message, one per round.","Click the battle title for the full-screen arena."],"attack potion heal arena battle"],
  ["forge","How do I make my own Moveset or Domain?","Games","",["Open Moveset Forge, then Movesets.","Open Forge: write a battle cry and stack WHEN and THEN rules.","Name a Domain to give it an expansion. The book button on a battle explains more."],"build create domain expansion custom attack effect"],
  ["vault","How do I move a Moveset to another server?","Games","",["Open Moveset Vault from the site menu.","Save it, switch server, then press Add.","Borrow a move to rename it and add it to another Moveset."],"copy share library transfer"],
  ["roadmap","How do I suggest an idea?","Community","/roadmap suggest",["Give it a short title.","Vote for others with /roadmap vote."],"suggestion vote feedback"],
  ["intro","How do I introduce myself?","Community","/intro edit",["Fill in the pop-up and send it.","It stays off the website unless you turn that on with /intro website."],"profile card about me"],
  ["wrapped","How do I see our month in review?","Community","/wrapped show",["Choose month or year."],"stats recap activity"],
  ["events","How do I RSVP to an event?","Server Management","/calendar rsvp",["Pick the event, or press the button on its post.","Staff create events in /setup, then run /calendar post."],"calendar going attend"],
  ["custom","How do I make my own command?","Server Management","/custom set",["Give it a name and a reply, or choose a template.","{user} and {server} fill themselves in.","Anyone allowed can use /custom run."],"template reply"],
  ["forms","How do I take applications?","Server Management","/form create",["Name the form, pick a staff channel and write the questions.","Members use /form open."],"apply report signup questionnaire"],
  ["lockdown","How do I stop a spam raid?","Server Management","/lockdown start",["Save the channels once with /lockdown preset.","Start it with confirm set to True.","It restores itself, or use /lockdown end."],"lock emergency attack"]
];
