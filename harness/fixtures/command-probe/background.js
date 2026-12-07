browser.commands.onCommand.addListener((name) => {
  browser.tabs.create({ url: `about:blank#${name}` });
});
