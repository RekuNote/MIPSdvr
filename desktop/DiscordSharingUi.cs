using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace MIPSdvr.Desktop;

public partial class MainWindow
{
 readonly DiscordPresenceController discordPresence=new();bool discordClosing,discordClosed;
 void InitializeDiscordSharing()
 {
  if(ManagePanel.Content is not StackPanel container)return;
  var panel=new StackPanel();panel.Children.Add(new TextBlock{Text="Discord activity",FontSize=18,FontWeight=FontWeights.SemiBold});
  panel.Children.Add(new TextBlock{Text="Friends can see what your DVR is playing or recording, its playback timer, public programme artwork and an exactly matched channel logo. Private server addresses and account tokens stay on your DVR. Discord must be running on this PC.",TextWrapping=TextWrapping.Wrap,Foreground=(Brush)FindResource("MutedBrush"),Margin=new(0,8,0,10)});
  var sharing=new CheckBox{Content="Share watching and recording activity with Discord",IsChecked=settings.Discord.Enabled};panel.Children.Add(sharing);
  panel.Children.Add(new TextBlock{Text="Discord application ID (advanced)",Foreground=(Brush)FindResource("MutedBrush"),Margin=new(0,8,0,5)});
  var identifier=new TextBox{Text=settings.Discord.ApplicationId,MaxLength=20,MinWidth=240,HorizontalAlignment=HorizontalAlignment.Left};panel.Children.Add(identifier);
  var save=new Button{Content="Save Discord settings",HorizontalAlignment=HorizontalAlignment.Left,Margin=new(0,12,0,0)};panel.Children.Add(save);
  save.Click+=async(_,_)=>{if(preview){Status("Preview only; Discord and settings are unchanged.");return;}try{var applicationId=identifier.Text.Trim();if(sharing.IsChecked==true&&!DiscordSharingSettings.ValidApplicationId(applicationId))throw new ArgumentException("Enter a valid Discord application ID.");settings.Discord=new(){Enabled=sharing.IsChecked==true,ApplicationId=applicationId};settings.Save();await ConfigureDiscord();Status(settings.Discord.Enabled?"Discord sharing enabled for actual paired DVR activity.":"Discord activity sharing is off.");}catch(Exception error){Error(error);}};
  container.Children.Insert(Math.Min(1,container.Children.Count),new Border{CornerRadius=new(9),Background=DesktopTheme.Brush(Color.FromRgb(12,34,59)),BorderBrush=DesktopTheme.Brush(Color.FromRgb(52,87,117)),BorderThickness=new(1),Padding=new(19),Margin=new(0,0,0,15),Child=panel});
  Closing+=async(_,e)=>{if(e.Cancel||preview||discordClosed)return;e.Cancel=true;if(discordClosing)return;discordClosing=true;await discordPresence.DisposeAsync();discordClosed=true;Close();};
 }
 async Task ConfigureDiscord(){if(!preview)await discordPresence.Configure(settings.Discord.Enabled,settings.Discord.ApplicationId,device);}
}
