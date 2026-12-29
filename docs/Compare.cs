using System;
using System.IO;
using System.Linq;
using System.Windows.Forms;
class Compare {
    static void Main(){
        var original=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"project");
        var desktop=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        var folders=Directory.GetDirectories(desktop,"yblab_*");
        var message="Binary comparison against original on test CD\r\n";
        if (folders.Length==0) message+="No yblab_* restore folder on the desktop.";
        foreach (var output in folders) {
            var ok=true;
            var files=Directory.GetFiles(original,"*",SearchOption.AllDirectories);
            string[] dirs=Directory.GetDirectories(original,"*",SearchOption.AllDirectories);
            message+="\r\n" + Path.GetFileName(output)+"\r\n";
            foreach(string f in files){
                var rel=f.Substring(original.Length+1);
                var p=Path.Combine(output,rel);
                bool same=File.Exists(p) && File.ReadAllBytes(f).SequenceEqual(File.ReadAllBytes(p));
                message+=(same?"OK     ":"FAIL    ")+rel+"\r\n";
                ok &= same;
            }
            ok &= Directory.GetFiles(output,"*",SearchOption.AllDirectories).Length==files.Length;
            ok &= Directory.GetDirectories(output,"*",SearchOption.AllDirectories).Length==dirs.Length;
            ok &= dirs.All(x=>Directory.Exists(Path.Combine(output,x.Substring(original.Length+1))));
            message+=ok?"PASS - all bytes and folder names match.\r\n":"FAIL - contents differ.\r\n";
        }
        MessageBox.Show(message,"Independent check | Yuben VM");
    }
}
